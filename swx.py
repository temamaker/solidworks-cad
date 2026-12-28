"""swx - thin, tested helpers for driving SOLIDWORKS from Python (pywin32, early binding).

Conventions
- cast() only works towards an object's own interface (IFace2 for a face, IFeature for a feature,
  IModelDoc2/IPartDoc/IAssemblyDoc for a document, IEntity for faces/edges/vertices). A wrong
  cast does NOT raise - it silently calls a different member. E.g. an ISketch is not an IFeature:
  get the feature with feature(doc, name) and the sketch with f.GetSpecificFeature2().
- Typed objects take plain values for [out] parameters and return them in a tuple:
  doc, err, warn = sw.OpenDoc6(path, type, opts, cfg, 0, 0). Pass None for null objects.
- Helper arguments/results are in mm, degrees, grams, mm^3. The raw API is metres, radians, kg.
- Every COM object handed back by a helper is cast to its typed interface, so methods need
  parentheses and properties do not - exactly as in the API help. Objects that come out of raw
  API *arrays* (GetFaces, GetEdges, GetFeatures, GetComponents ...) are untyped: wrap each
  with cast(obj, "IFace2") etc. before use, or use the list helpers here.
- Nothing here hides failures: creators raise SwxError when SOLIDWORKS returns nothing.

Quick start
    from swx import *
    sw = connect()
    doc = new_part()
    sk = Sketch(doc, "Front Plane")
    sk.polyline([(0, 0), (100, 0), (100, 50), (0, 50)])
    name = sk.close()
    extrude(doc, name, 20)
    print(mass_props(doc)); snapshot(doc, r"C:\\tmp\\p.png")
"""
import math
import os
import time

import pythoncom
import win32com.client as wc
from win32com.client import VARIANT, gencache

def _sw_dir():
    """Install folder of the newest SOLIDWORKS found in the registry."""
    import winreg
    best = None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\SolidWorks") as k:
            i = 0
            while True:
                try:
                    name = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                if name.upper().startswith("SOLIDWORKS 20"):
                    try:
                        with winreg.OpenKey(k, name + r"\Setup") as sk:
                            d = winreg.QueryValueEx(sk, "SolidWorks Folder")[0]
                        if os.path.exists(os.path.join(d, "sldworks.tlb")) and (best is None or name > best[0]):
                            best = (name, d)
                    except OSError:
                        pass
    except OSError:
        pass
    return best[1] if best else r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS"


SW_DIR = _sw_dir()


class SwxError(RuntimeError):
    pass


def _load(tlb):
    la = pythoncom.LoadTypeLib(os.path.join(SW_DIR, tlb)).GetLibAttr()
    return gencache.EnsureModule(la[0], la[1], la[3], la[4])


swm = _load("sldworks.tlb")      # typed interface classes: swm.IModelDoc2, swm.IFace2 ...
_load("swconst.tlb")
K = wc.constants                 # every swconst enum member: K.swEndCondThroughAll ... (dir(K) is empty; use swdoc.py --enum)

_sw = None


def cast(obj, iface):
    """Cast any COM object (typed, untyped, or raw) to a typed interface, e.g. cast(f, 'IFace2')."""
    if obj is None:
        return None
    cls = getattr(swm, iface)
    raw = getattr(obj, "_oleobj_", obj)
    try:
        raw = raw.QueryInterface(cls.CLSID, pythoncom.IID_IDispatch)
    except pythoncom.com_error:
        pass
    return cls(raw)


def casts(seq, iface):
    return [cast(o, iface) for o in (seq or ())]


def dbl_array(seq):
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, [float(v) for v in seq])


def obj_array(seq):
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_DISPATCH, [getattr(o, "_oleobj_", o) for o in seq])


def byref_int(v=0):
    return VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, v)


EMPTY = VARIANT(pythoncom.VT_EMPTY, None)


# ----------------------------------------------------------------------------- process health
def sw_process():
    """(pid, private_GB, responding) of the running SLDWORKS.exe, or None. Works when SOLIDWORKS is hung."""
    import json, subprocess
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "Get-Process SLDWORKS -ErrorAction SilentlyContinue | Select-Object Id,PrivateMemorySize64,Responding | ConvertTo-Json"],
                         capture_output=True, text=True).stdout.strip()
    if not out:
        return None
    j = json.loads(out)
    j = j[0] if isinstance(j, list) else j
    return j["Id"], j["PrivateMemorySize64"] / 2 ** 30, bool(j["Responding"])


def sw_dialogs():
    """Titles and texts of SOLIDWORKS dialog boxes currently open (no screenshot needed).
    A COM call that never returns usually means one of these is waiting."""
    import win32gui, win32process
    p = sw_process()
    found = []
    if not p:
        return found

    def each(h, _):
        if win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] == p[0] \
                and win32gui.GetClassName(h) == "#32770":
            texts = []
            win32gui.EnumChildWindows(h, lambda c, __: texts.append(win32gui.GetWindowText(c)) or True, None)
            found.append((win32gui.GetWindowText(h), [t for t in texts if t]))
        return True

    win32gui.EnumWindows(each, None)
    return found


class ok_boxes:
    """with ok_boxes() as b: single-button SOLIDWORKS message boxes are closed meanwhile (they would block the call
    that raised them for ever). b.count = how many there were. Boxes with a choice stay: sw_dialogs() shows them."""
    def __init__(self, pid=None):
        self.pid, self.count, self._stop = pid or app().GetProcessID(), 0, False

    def _run(self):
        import win32con, win32gui, win32process

        def top(h, _):
            if (win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "#32770"
                    and win32process.GetWindowThreadProcessId(h)[1] == self.pid):
                b = []
                win32gui.EnumChildWindows(h, lambda c, __: (win32gui.GetClassName(c) == "Button"
                                                            and win32gui.IsWindowVisible(c) and b.append(c)) or True, None)
                if len(b) == 1 and h not in self._seen:
                    self._seen.add(h)
                    self.count += 1
                    win32gui.PostMessage(b[0], win32con.BM_CLICK, 0, 0)
            return True
        while not self._stop:
            try:
                win32gui.EnumWindows(top, None)
            except Exception:
                pass
            time.sleep(0.3)

    def __enter__(self):
        import threading
        self._seen = set()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()
        return self

    def __exit__(self, *a):
        self._stop = True
        self._t.join(2)
        return False


def start_sw():
    """Make sure SOLIDWORKS is running and warmed up (starts it if needed, opens and closes a blank
    part so templates and libraries are loaded). Call this BEFORE anything time-critical,
    e.g. a demo. Returns True if this call started SOLIDWORKS (then it is yours to close with quit_sw),
    False if it was already running (it may hold the user's documents: leave it open)."""
    was_running = sw_process() is not None
    connect()
    d = new_part()
    close(d)
    return not was_running


def open_docs():
    """[(title, path, unsaved?)] of every document open in the session."""
    out = []
    d = app().GetFirstDocument()
    while d is not None:
        d = cast(d, "IModelDoc2")
        out.append((d.GetTitle(), d.GetPathName(), bool(d.GetSaveFlag())))
        d = d.GetNext()
    return out


def quit_sw(discard_unsaved=False):
    """Close every document and exit SOLIDWORKS - the tidy end of a job on a session the agent
    started. Refuses while any document has unsaved changes unless discard_unsaved=True (save your
    work first; never discard documents the user may have opened). Returns the list of documents
    that were closed."""
    global _sw
    if sw_process() is None:
        return []
    docs = open_docs()
    dirty = [t for t, p, unsaved in docs if unsaved]
    if dirty and not discard_unsaved:
        raise SwxError("unsaved documents open: %s - save them, or quit_sw(discard_unsaved=True) if they are scratch" % dirty)
    sw = app()
    sw.CloseAllDocuments(True)
    sw.ExitApp()
    for _ in range(60):
        if sw_process() is None:
            break
        time.sleep(1)
    else:
        raise SwxError("SOLIDWORKS did not exit - check sw_dialogs()")
    _sw = None
    return docs


def _md5(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.md5(f.read()).hexdigest()


def _reg(key, name, value=None, typ=None, delete=False):
    """Read (value, type) of an HKCU registry value, None if absent; or write / delete it."""
    import winreg
    if value is None and not delete:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                return winreg.QueryValueEx(k, name)
        except OSError:
            return None
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
        if delete:
            winreg.DeleteValue(k, name)
        else:
            winreg.SetValueEx(k, name, 0, typ, value)


class preserved:
    """with preserved(folder, files=[...], registry=[(key, value_name)]):  change them, do the job

    The general rule for every setting or data file of the user: back up first, restore right after the
    job, verify. On entry the files are copied to `folder` and their md5 and the HKCU registry values
    noted in folder\\restore.json; on exit - also after an error - everything is put back and compared, and
    SwxError is raised if anything differs. If the script or the PC dies in between, run
    restore_preserved(folder). Files SOLIDWORKS keeps open: enter and leave with SOLIDWORKS closed."""
    def __init__(self, folder, files=(), registry=()):
        self.folder, self.files, self.registry = os.path.abspath(folder), [os.path.abspath(f) for f in files], list(registry)

    def __enter__(self):
        import json, shutil
        os.makedirs(self.folder, exist_ok=True)
        j = os.path.join(self.folder, "restore.json")
        if os.path.exists(j):
            raise SwxError("an earlier job was not restored: run restore_preserved(%r) first" % self.folder)
        fs = []
        for i, f in enumerate(self.files):
            if not os.path.isfile(f):
                fs.append(dict(path=f, copy=None, md5=None))          # did not exist: removed again on restore
                continue
            c = os.path.join(self.folder, "%02d_%s" % (i, os.path.basename(f)))
            shutil.copy2(f, c)
            h = _md5(f)
            if _md5(c) != h:
                raise SwxError("backup copy of %s differs - nothing was changed" % f)
            fs.append(dict(path=f, copy=c, md5=h))
        rg = [dict(key=k, name=n, value=(_reg(k, n) or (None, None))[0], type=(_reg(k, n) or (None, None))[1]) for k, n in self.registry]
        with open(j + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(dict(files=fs, registry=rg), fh, indent=1)
        os.replace(j + ".tmp", j)
        return self

    def __exit__(self, *a):
        restore_preserved(self.folder)
        return False


def restore_preserved(folder):
    """Put back what preserved() saved in `folder`, verify md5s and registry values, and retire the note
    (restore.json -> restored.json; the copies stay). Raises SwxError naming what could not be restored.
    -> list of the files and values restored."""
    import json, shutil
    j = os.path.join(os.path.abspath(folder), "restore.json")
    if not os.path.exists(j):
        raise SwxError("nothing to restore in %s" % folder)
    with open(j, encoding="utf-8") as fh:
        d = json.load(fh)
    bad, done = [], []
    for f in d["files"]:
        try:
            if f["copy"] is None:
                if os.path.exists(f["path"]):
                    os.remove(f["path"])
            elif not os.path.isfile(f["path"]) or _md5(f["path"]) != f["md5"]:
                shutil.copy2(f["copy"], f["path"])
            if f["copy"] is not None and _md5(f["path"]) != f["md5"]:
                raise OSError("md5 differs after the restore")
            done.append(f["path"])
        except OSError as e:
            bad.append("%s: %s" % (f["path"], e))
    for r in d["registry"]:
        try:
            if r["type"] is None:
                if _reg(r["key"], r["name"]) is not None:
                    _reg(r["key"], r["name"], delete=True)
            else:
                _reg(r["key"], r["name"], r["value"], r["type"])
            if (_reg(r["key"], r["name"]) or (None,))[0] != r["value"]:
                raise OSError("value differs after the restore")
            done.append("%s\\%s" % (r["key"], r["name"] or "(Default)"))
        except OSError as e:
            bad.append("%s\\%s: %s" % (r["key"], r["name"], e))
    if bad:
        raise SwxError("NOT RESTORED (copies and restore.json are in %s): %s" % (folder, "; ".join(bad)))
    os.replace(j, os.path.join(os.path.dirname(j), "restored.json"))
    return done


def restart_sw(max_gb=None):
    """Close all documents, exit SOLIDWORKS cleanly and start a fresh instance (SAVE FIRST - unsaved
    work is discarded). With max_gb, only restarts when the process uses more memory than that.
    SOLIDWORKS leaks memory over long automated sessions (about 2 GB with one document open is
    normal; it died with 'out of memory' at 7 GB on a 16 GB machine): call restart_sw(max_gb=4.5)
    between jobs. Document objects from before a restart are dead - re-open what you need."""
    global _sw
    p = sw_process()
    if p and max_gb is not None and p[1] < max_gb:
        return False
    if p:
        try:
            sw = app()
            sw.CloseAllDocuments(True)
            sw.ExitApp()
        except Exception:
            pass
        for _ in range(60):
            if sw_process() is None:
                break
            time.sleep(1)
        else:
            raise SwxError("SOLIDWORKS did not exit - check sw_dialogs() / sw_process()")
    _sw = None
    time.sleep(2)
    connect()
    return True


# ----------------------------------------------------------------------------- application
def connect(visible=True):
    """Attach to (or start) SOLIDWORKS. Turns off the 'input dimension value' popup."""
    global _sw
    _sw = cast(wc.Dispatch("SldWorks.Application"), "ISldWorks")
    _sw.Visible = visible
    _sw.SetUserPreferenceToggle(K.swInputDimValOnCreate, False)
    return _sw


def app():
    return _sw or connect()


class fast_api:
    """`with fast_api(): ...` - makes out-of-process API calls about 30x faster (8 ms -> 0.2 ms per
    call measured on SOLIDWORKS 2025) by setting ISldWorks.CommandInProgress for the block.
    Use it around query-heavy code (edges(), faces(), big builds). It is always switched off
    again on exit; never leave it on, the user interface is throttled while it is set."""

    def __enter__(self):
        app().CommandInProgress = True
        return self

    def __exit__(self, *exc):
        try:
            app().CommandInProgress = False
        except Exception:
            pass
        return False


def new_part(template=None):
    sw = app()
    template = template or sw.GetUserPreferenceStringValue(K.swDefaultTemplatePart)
    doc = cast(sw.NewDocument(template, 0, 0, 0), "IModelDoc2")
    if doc is None:
        raise SwxError("NewDocument failed for template %r" % template)
    set_units_mmgs(doc)
    return doc


def new_assembly(template=None):
    sw = app()
    template = template or sw.GetUserPreferenceStringValue(K.swDefaultTemplateAssembly)
    doc = cast(sw.NewDocument(template, 0, 0, 0), "IModelDoc2")
    if doc is None:
        raise SwxError("NewDocument failed for template %r" % template)
    set_units_mmgs(doc)
    return doc


def set_units_mmgs(doc):
    doc.Extension.SetUserPreferenceInteger(K.swUnitSystem, 0, K.swUnitSystem_MMGS)


def open_doc(path, config="", silent=True, read_only=False):
    """Open a .SLDPRT/.SLDASM/.SLDDRW. Returns typed IModelDoc2; raises with the swFileLoadError code."""
    ext = os.path.splitext(path)[1].lower()
    typ = {".sldprt": K.swDocPART, ".sldasm": K.swDocASSEMBLY, ".slddrw": K.swDocDRAWING}[ext]
    opts = (K.swOpenDocOptions_Silent if silent else 0) | (K.swOpenDocOptions_ReadOnly if read_only else 0)
    doc, err, warn = app().OpenDoc6(path, typ, opts, config, 0, 0)
    if doc is None:
        hint = " (a different file with the same name is already open - close it or close_all())" if err == 65536 else ""
        raise SwxError("OpenDoc6 failed: swFileLoadError_e=%s warning=%s path=%s%s" % (err, warn, path, hint))
    doc = cast(doc, "IModelDoc2")
    activate(doc)
    return doc


def activate(doc):
    app().ActivateDoc3(doc.GetTitle(), False, K.swDontRebuildActiveDoc, 0)
    return doc


def active_doc():
    return cast(app().ActiveDoc, "IModelDoc2")


def save_as(doc, path, copy=False):
    """Save under a new name/format (.SLDPRT, .STEP ...), overwriting silently. Like the UI's Save As,
    the open document BECOMES the new file (the old file stays on disk, no longer open). copy=True
    writes a copy and keeps working on the current file. Saving onto a file that is open in the
    session fails (swFileSaveError 1): close that document first."""
    path = os.path.abspath(path)
    opts = K.swSaveAsOptions_Silent | (K.swSaveAsOptions_Copy if copy else 0)
    ok, err, warn = doc.Extension.SaveAs3(path, K.swSaveAsCurrentVersion, opts, None, None, 0, 0)
    if not ok:
        raise SwxError("SaveAs failed: swFileSaveError_e=%s warning=%s path=%s" % (err, warn, path))
    return path


def save(doc):
    """Save the document in place."""
    ok, err, warn = doc.Save3(K.swSaveAsOptions_Silent, 0, 0)
    if not ok:
        raise SwxError("Save failed: swFileSaveError_e=%s warning=%s" % (err, warn))


def close(doc):
    app().CloseDoc(doc.GetTitle())


def close_all():
    app().CloseAllDocuments(True)


def rebuild(doc):
    """Force a full rebuild and return the list of features that carry errors/warnings."""
    doc.ForceRebuild3(False)
    return feature_errors(doc)


# ----------------------------------------------------------------------------- selection
def clear(doc):
    doc.ClearSelection2(True)


def select(doc, name, typ, append=False, mark=0):
    """Select by name. typ: 'PLANE', 'SKETCH', 'BODYFEATURE', 'AXIS', 'COORDSYS', 'COMPONENT',
    'DIMENSION', 'SKETCHSEGMENT' ... (swSelectType strings, see `swdoc.py --enum swSelectType_e`)."""
    ok = doc.Extension.SelectByID2(name, typ, 0, 0, 0, append, mark, None, 0)
    if not ok:
        raise SwxError("could not select %r (%s)" % (name, typ))
    return ok


def select_obj(doc, obj, append=False, mark=0):
    """Select a face/edge/vertex/feature/component/sketch-segment OBJECT, with a selection mark."""
    sm = cast(doc.SelectionManager, "ISelectionMgr")
    if not append:
        doc.ClearSelection2(True)
    sd = sm.CreateSelectData()
    sd.Mark = mark
    n = sm.GetSelectedObjectCount2(-1)
    sm.AddSelectionListObject(getattr(obj, "_oleobj_", obj), sd)
    if sm.GetSelectedObjectCount2(-1) != n + 1:
        raise SwxError("could not select object %r" % (obj,))
    return True


def select_at(doc, x, y, z, typ="FACE", append=False, mark=0):
    """Select the FACE/EDGE/VERTEX that passes through model point (mm). Prefer find_faces/find_edges."""
    ok = doc.Extension.SelectByID2("", typ, x / 1e3, y / 1e3, z / 1e3, append, mark, None, 0)
    if not ok:
        raise SwxError("nothing of type %s at (%s, %s, %s)" % (typ, x, y, z))
    return ok


# ----------------------------------------------------------------------------- sketching
class Sketch:
    """Open a sketch on a plane name ('Front Plane') or on a planar face object and draw in mm.

    Coordinates are SKETCH coordinates. On the three default planes of a default template:
      Front Plane: sketch (x, y) = model ( x,  y)   normal +Z
      Top Plane:   sketch (x, y) = model ( x, -z)   normal +Y
      Right Plane: sketch (x, y) = model (-z,  y)   normal +X
    For faces / derived planes do not guess: use sk.to_sketch(X, Y, Z) or sk.to_model(x, y).
    Geometry is added with AddToDB on, so nothing snaps or auto-relates: what you type is what
    you get, and endpoints that should meet must be numerically identical (compute them once).
    """

    def __init__(self, doc, on):
        self.doc = doc
        clear(doc)
        if isinstance(on, str):
            select(doc, on, "PLANE")
        else:
            select_obj(doc, on)
        self.m = doc.SketchManager
        self.m.InsertSketch(True)
        self.sk = cast(self.m.ActiveSketch, "ISketch")
        if self.sk is None:
            raise SwxError("sketch did not open on %r" % (on,))
        self.name = None
        self.m.AddToDB = True
        self.m.DisplayWhenAdded = False

    # -- transforms
    def to_sketch(self, X, Y, Z):
        mu = cast(app().GetMathUtility(), "IMathUtility")
        p = cast(mu.CreatePoint(dbl_array((X / 1e3, Y / 1e3, Z / 1e3))), "IMathPoint")
        q = cast(p.MultiplyTransform(self.sk.ModelToSketchTransform), "IMathPoint").ArrayData
        return (q[0] * 1e3, q[1] * 1e3)

    def to_model(self, x, y):
        mu = cast(app().GetMathUtility(), "IMathUtility")
        p = cast(mu.CreatePoint(dbl_array((x / 1e3, y / 1e3, 0))), "IMathPoint")
        inv = cast(self.sk.ModelToSketchTransform, "IMathTransform").Inverse()
        q = cast(p.MultiplyTransform(inv), "IMathPoint").ArrayData
        return (q[0] * 1e3, q[1] * 1e3, q[2] * 1e3)

    # -- entities
    def _chk(self, seg, what):
        if seg is None:
            raise SwxError("sketch %s failed: %s" % (self.name, what))
        return seg

    def line(self, x1, y1, x2, y2, construction=False):
        s = self._chk(self.m.CreateLine(x1 / 1e3, y1 / 1e3, 0, x2 / 1e3, y2 / 1e3, 0), "line")
        if construction:
            cast(s, "ISketchSegment").ConstructionGeometry = True
        return s

    def centerline(self, x1, y1, x2, y2):
        return self._chk(self.m.CreateCenterLine(x1 / 1e3, y1 / 1e3, 0, x2 / 1e3, y2 / 1e3, 0), "centerline")

    def circle(self, cx, cy, r):
        return self._chk(self.m.CreateCircleByRadius(cx / 1e3, cy / 1e3, 0, r / 1e3), "circle")

    def arc(self, cx, cy, x1, y1, x2, y2, ccw=True):
        """Arc about (cx, cy) from (x1, y1) to (x2, y2), counter-clockwise unless ccw=False."""
        return self._chk(self.m.CreateArc(cx / 1e3, cy / 1e3, 0, x1 / 1e3, y1 / 1e3, 0, x2 / 1e3, y2 / 1e3, 0,
                                          1 if ccw else -1), "arc")

    def arc3(self, x1, y1, x2, y2, xm, ym):
        """Arc from point 1 to point 2 passing through (xm, ym)."""
        return self._chk(self.m.Create3PointArc(x1 / 1e3, y1 / 1e3, 0, x2 / 1e3, y2 / 1e3, 0, xm / 1e3, ym / 1e3, 0), "arc3")

    def rect(self, x1, y1, x2, y2):
        r = self._chk(self.m.CreateCornerRectangle(x1 / 1e3, y1 / 1e3, 0, x2 / 1e3, y2 / 1e3, 0), "rect")
        # After one restart in a test run the tool made SQUARES of the shorter side, 11 times (cause not found; a held
        # Shift key does that in the interface): check, and if wrong draw 4 lines
        got = []
        for q in r:
            q = cast(q, "ISketchSegment")
            if not q.ConstructionGeometry and q.GetType() == 0:
                a = cast(q, "ISketchLine")
                for p in (a.GetStartPoint2(), a.GetEndPoint2()):
                    p = cast(p, "ISketchPoint")
                    got.append((p.X * 1e3, p.Y * 1e3))
        want = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
        is_ = (min(p[0] for p in got), min(p[1] for p in got), max(p[0] for p in got), max(p[1] for p in got))
        if max(abs(a - b) for a, b in zip(is_, want)) < 1e-6:
            return r
        clear(self.doc)
        for q in r:
            cast(q, "ISketchSegment").Select4(True, None)
        self.doc.EditDelete()
        return tuple(self.polyline([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], merge=True))

    def polyline(self, pts, closed=True, merge=False):
        """Chain of lines through pts. merge=True merges the shared endpoints - do this for sketches
        you will dimension (a 'driven model'), otherwise the corners are separate points and
        dimensions/relations do not hold the shape together."""
        pts = list(pts)
        if closed:
            pts.append(pts[0])
        segs = [self.line(a[0], a[1], b[0], b[1]) for a, b in zip(pts, pts[1:])]
        if merge:
            pairs = list(zip(segs, segs[1:])) + ([(segs[-1], segs[0])] if closed else [])
            for a, b in pairs:
                self.relate([Sketch.point(a, 1), Sketch.point(b, 0)], "sgMERGEPOINTS")
        return segs

    def slot(self, x1, y1, x2, y2, width):
        """Straight slot between two arc centres."""
        return self._chk(self.m.CreateSketchSlot(K.swSketchSlotCreationType_line, K.swSketchSlotLengthType_CenterCenter,
                                                 width / 1e3, x1 / 1e3, y1 / 1e3, 0, x2 / 1e3, y2 / 1e3, 0,
                                                 0, 0, 0, 1, False), "slot")

    # -- relations and driving dimensions (needed whenever the model must stay editable:
    #    configurations, equations, "change dimension X" stages). Items are sketch segment /
    #    point objects, or (name, type) tuples such as ORIGIN.
    def _sel(self, items):
        clear(self.doc)
        for i, o in enumerate(items):
            if isinstance(o, tuple):
                select(self.doc, o[0], o[1], append=i > 0)
            else:
                select_obj(self.doc, o, append=i > 0)

    def relate(self, items, rel):
        """Add a relation: 'sgHORIZONTAL2D' 'sgVERTICAL2D' 'sgCOINCIDENT' 'sgMERGEPOINTS' 'sgTANGENT'
        'sgCONCENTRIC' 'sgSYMMETRIC' (2 entities + centerline) 'sgPARALLEL' 'sgPERPENDICULAR'
        'sgSAMELENGTH' 'sgCORADIAL' 'sgCOLINEAR' 'sgMIDPOINT' 'sgFIXED' 'sgHORIZONTALPOINTS2D' 'sgVERTICALPOINTS2D'."""
        self._sel(items)
        self.doc.SketchAddConstraints(rel)
        clear(self.doc)

    def dim(self, items, name=None, kind="auto", at=(0, 0)):
        """Add a driving dimension to 1-2 selected entities and optionally rename it (-> 'name@SketchN').
        kind: 'auto' | 'h' | 'v'. at = text position in sketch mm (its side decides some angle/arc cases).
        The dimension takes the CURRENT geometric value; change it later with set_dim()."""
        self._sel(items)
        X, Y, Z = self.to_model(at[0], at[1])
        fn = {"auto": self.doc.AddDimension2, "h": self.doc.AddHorizontalDimension2,
              "v": self.doc.AddVerticalDimension2}[kind]
        dd = fn(X / 1e3, Y / 1e3, Z / 1e3)
        if dd is None:
            raise SwxError("dimension not created (bad selection, or it would over-define the sketch)")
        d = cast(cast(dd, "IDisplayDimension").GetDimension2(0), "IDimension")
        if name:
            d.Name = name
        clear(self.doc)
        return d

    @staticmethod
    def center(seg):
        """Centre ISketchPoint of a circle or arc segment, for relations/dimensions."""
        return cast(cast(seg, "ISketchArc").GetCenterPoint2(), "ISketchPoint")

    @staticmethod
    def point(seg, which):
        """Start (0) or end (1) ISketchPoint of a line segment, for relations/dimensions."""
        l = cast(seg, "ISketchLine")
        return cast(l.GetStartPoint2() if which == 0 else l.GetEndPoint2(), "ISketchPoint")

    def status(self):
        """'under' | 'full' | 'over' | 'nosolution' | 'invalid' - aim for 'full' on parametric sketches."""
        c = self.sk.GetConstrainedStatus()
        return {1: "unknown", 2: "under", 3: "full", 4: "over", 5: "nosolution", 6: "invalid"}.get(c, c)

    def close(self):
        """Exit the sketch. Returns its feature name (use it with extrude/cut/revolve)."""
        self.m.AddToDB = False
        self.m.DisplayWhenAdded = True
        self.m.InsertSketch(True)
        if self.name is None:
            self.name = cast(self.doc.Extension.GetLastFeatureAdded(), "IFeature").Name
        clear(self.doc)
        return self.name


ORIGIN = ("Point1@Origin", "EXTSKETCHPOINT")     # the part origin, as a selectable item in a sketch


def edit_sketch(doc, name):
    """Re-open an existing sketch for editing; returns a Sketch wrapper (call .close() after)."""
    s = Sketch.__new__(Sketch)
    s.doc = doc
    clear(doc)
    select(doc, name, "SKETCH")
    doc.EditSketch()
    s.m = doc.SketchManager
    s.sk = cast(s.m.ActiveSketch, "ISketch")
    if s.sk is None:
        raise SwxError("could not edit sketch %r" % name)
    s.name = name
    s.m.AddToDB = True
    s.m.DisplayWhenAdded = False
    return s


def sketch_segments(doc, name):
    """Describe the segments of a sketch (mm, sketch coordinates) - for reading provided parts."""
    f = feature(doc, name)
    sk = cast(f.GetSpecificFeature2(), "ISketch")
    out = []
    for s in casts(sk.GetSketchSegments(), "ISketchSegment"):
        t = s.GetType()
        d = {"construction": bool(s.ConstructionGeometry), "len": s.GetLength() * 1e3}
        if t == K.swSketchLINE:
            l = cast(s, "ISketchLine")
            a, b = cast(l.GetStartPoint2(), "ISketchPoint"), cast(l.GetEndPoint2(), "ISketchPoint")
            d.update(type="line", p1=(a.X * 1e3, a.Y * 1e3), p2=(b.X * 1e3, b.Y * 1e3))
        elif t == K.swSketchARC:
            a = cast(s, "ISketchArc")
            c, p, q = (cast(x, "ISketchPoint") for x in (a.GetCenterPoint2(), a.GetStartPoint2(), a.GetEndPoint2()))
            d.update(type="circle" if a.IsCircle() else "arc", c=(c.X * 1e3, c.Y * 1e3), r=a.GetRadius() * 1e3,
                     p1=(p.X * 1e3, p.Y * 1e3), p2=(q.X * 1e3, q.Y * 1e3))
        else:
            d.update(type="other:%s" % t)
        out.append(d)
    return out


# ----------------------------------------------------------------------------- features
def _feat(f, what):
    if f is None:
        raise SwxError("%s failed (SOLIDWORKS returned no feature) - check selection, profile closure, direction" % what)
    return cast(f, "IFeature")


def _end(depth, through_all, midplane):
    if through_all:
        return K.swEndCondThroughAll, 0.0
    if midplane:
        return K.swEndCondMidPlane, depth / 1e3
    return K.swEndCondBlind, depth / 1e3


def extrude(doc, sketch, depth, depth2=None, midplane=False, reverse=False, merge=True, draft_deg=0.0,
            draft_outward=False):
    """Boss-extrude a closed sketch. depth mm along the sketch normal (reverse=True flips);
    depth2 adds a second direction; midplane=True makes depth the TOTAL symmetric depth.
    draft_deg tapers the walls; whether the taper narrows or widens flips with `reverse`, so check
    the bbox after a drafted extrude and toggle draft_outward if it grew instead of shrinking."""
    clear(doc)
    select(doc, sketch, "SKETCH")
    t1, d1 = _end(depth, False, midplane)
    single = depth2 is None
    f = doc.FeatureManager.FeatureExtrusion3(
        single, False, reverse, t1, K.swEndCondBlind, d1, 0.0 if single else depth2 / 1e3,
        draft_deg != 0, False, not draft_outward, False, math.radians(draft_deg), 0.0,
        False, False, False, False, merge, True, True, K.swStartSketchPlane, 0.0, False)
    return _feat(f, "extrude of %s" % sketch)


def cut(doc, sketch, depth=None, through_all=False, both=False, depth2=None, midplane=False, reverse=False,
        flip_side=False, draft_deg=0.0, draft_outward=False):
    """Cut-extrude. through_all=True (add both=True for both directions) or a blind depth in mm.
    The default direction is opposite to the sketch normal, which is not always into the material:
    if it raises or removes nothing, use reverse=True (a failed attempt leaves nothing behind but
    the sketch). flip_side=True removes everything outside the profile. draft_deg drafts the cut
    walls (outward-drafted cuts are often refused by SOLIDWORKS - a revolved or swept cut of the
    drafted profile is the fallback)."""
    clear(doc)
    select(doc, sketch, "SKETCH")
    t1, d1 = _end(depth or 0.0, through_all, midplane)
    single = not (both or depth2 is not None)
    t2, d2 = (K.swEndCondThroughAll, 0.0) if (both and through_all) else (K.swEndCondBlind, (depth2 or 0.0) / 1e3)
    f = doc.FeatureManager.FeatureCut4(
        single, flip_side, reverse, t1, t2, d1, d2, draft_deg != 0, False, not draft_outward, False,
        math.radians(draft_deg), 0.0,
        False, False, False, False, False, True, True, True, True, False,
        K.swStartSketchPlane, 0.0, False, False)
    return _feat(f, "cut of %s" % sketch)


def revolve(doc, sketch, angle_deg=360.0, is_cut=False, axis=None, merge=True, angle2_deg=None):
    """Revolve a closed sketch. The axis is the sketch's single centerline, or pass axis= a
    sketch segment object (e.g. the return value of sk.centerline(...)) when there are several.
    angle2_deg adds a second direction (angle_deg one way, angle2_deg the other)."""
    clear(doc)
    select(doc, sketch, "SKETCH")
    if axis is not None:
        select_obj(doc, axis, append=True, mark=16)
    f = doc.FeatureManager.FeatureRevolve2(
        angle2_deg is None, True, False, is_cut, False, False, K.swEndCondBlind, K.swEndCondBlind,
        math.radians(angle_deg), math.radians(angle2_deg or 0.0), False, False, 0.0, 0.0, 0, 0.0, 0.0, merge, True, True)
    return _feat(f, "revolve of %s" % sketch)


def fillet(doc, edges_or_faces, radius, propagate=True):
    """Constant-radius fillet on a list of edge and/or face objects. propagate=True runs along
    tangent edges (so it may fillet more than you selected - and edges it consumes can no longer
    be selected by a later fillet); propagate=False fillets exactly the selection."""
    clear(doc)
    items = list(edges_or_faces)
    if not items:
        raise SwxError("fillet: nothing to fillet")
    for i, e in enumerate(items):
        select_obj(doc, e, append=i > 0, mark=1)
    f = doc.FeatureManager.FeatureFillet3(194 | (1 if propagate else 0), radius / 1e3, 0.0, 0.0, K.swFeatureFilletType_Simple,
                                          K.swFilletOverFlowType_Default, K.swFeatureFilletCircular,
                                          EMPTY, EMPTY, EMPTY, EMPTY, EMPTY, EMPTY, EMPTY)
    return _feat(f, "fillet R%s" % radius)


def chamfer(doc, edges, dist, angle_deg=45.0, dist2=None):
    """Chamfer edges: angle-distance (default) or distance-distance when dist2 is given."""
    clear(doc)
    for i, e in enumerate(edges):
        select_obj(doc, e, append=i > 0)
    if dist2 is None:
        f = doc.FeatureManager.InsertFeatureChamfer(4, K.swChamferAngleDistance, dist / 1e3, math.radians(angle_deg),
                                                    0.0, 0.0, 0.0, 0.0)
    else:
        f = doc.FeatureManager.InsertFeatureChamfer(4, K.swChamferDistanceDistance, dist / 1e3, 0.0, dist2 / 1e3,
                                                    0.0, 0.0, 0.0)
    return _feat(f, "chamfer")


def shell(doc, faces_to_remove, thickness, outward=False):
    """Shell the body, removing the given face objects (empty list = closed hollow)."""
    before = {f.Name for f in features(doc)}
    clear(doc)
    for i, fc in enumerate(faces_to_remove):
        select_obj(doc, fc, append=i > 0, mark=1)
    doc.InsertFeatureShell(thickness / 1e3, outward)
    new = [f for f in features(doc) if f.Name not in before]
    if not new:
        raise SwxError("shell failed (thickness too large for a fillet/curvature, or bad face selection)")
    return new[-1]


def offset_plane(doc, base, distance, flip=False):
    """Reference plane offset from a plane name or planar face object by distance mm. Returns IFeature.
    flip=True (or a negative distance) = the other side of the base."""
    clear(doc)
    if isinstance(base, str):
        select(doc, base, "PLANE")
    else:
        select_obj(doc, base)
    if distance < 0:                                     # the API ignores the sign
        distance, flip = -distance, not flip
    opt = K.swRefPlaneReferenceConstraint_Distance | (K.swRefPlaneReferenceConstraint_OptionFlip if flip else 0)
    if doc.FeatureManager.InsertRefPlane(opt, distance / 1e3, 0, 0, 0, 0) is None:
        raise SwxError("offset plane failed")
    return cast(doc.Extension.GetLastFeatureAdded(), "IFeature")   # .Name -> 'Plane1'; sketch on it by name


def mirror(doc, plane, feature_names):
    """Mirror features about a plane name (or planar face object)."""
    clear(doc)
    if isinstance(plane, str):
        select(doc, plane, "PLANE", mark=2)
    else:
        select_obj(doc, plane, mark=2)
    for n in feature_names:
        select(doc, n, "BODYFEATURE", append=True, mark=1)
    return _feat(doc.FeatureManager.InsertMirrorFeature2(False, False, False, False, K.swFeatureScope_AllBodies), "mirror")


def hole_wizard(doc, pts, into, kind, fastener, size, through=True, depth=None, standard=None):
    """Hole Wizard hole(s) at model points pts (mm) on ONE planar face. into = unit vector pointing
    from outside into the material at that face (e.g. (0, 0, -1) for a face whose normal is +Z).
    kind: 'cbore' | 'csk' | 'hole'. fastener: a swWzdHoleStandardFastenerTypes_e value, e.g.
    K.swStandardAnsiMetricHexBolt, K.swStandardAnsiMetricPanHead, K.swStandardAnsiMetricSocketHeadCapScrew,
    K.swStandardAnsiMetricDrillSizes (kind='hole'). size: 'M5', 'M6', or the drill size text exactly as the
    library lists it (e.g. '\u00d83.0'). Fit is Normal. ALWAYS measure the result afterwards with faces(doc):
    the drawing's callout must match the diameters/depths actually produced. Measured in SW2025:
    ANSI Metric M5 hex bolt cbore = d5.5 thru, d12.24 x 3.58; M6 pan head = d6.6 thru, d13 x 4.6;
    blind drill holes get a 118 deg tip and `depth` is to the shoulder.
    To add positions to an EXISTING hole feature of a provided part, mirror or pattern the hole feature
    instead (points added to its 3D position sketch are not picked up)."""
    pts = list(pts)
    p = pts[0]
    clear(doc)
    if not doc.Extension.SelectByRay((p[0] - 10 * into[0]) / 1e3, (p[1] - 10 * into[1]) / 1e3, (p[2] - 10 * into[2]) / 1e3,
                                     into[0], into[1], into[2], 1e-5, 2, False, 0, 0):
        raise SwxError("hole_wizard: no face found at %s looking along %s" % (p, into))
    gt = {"cbore": K.swWzdCounterBore, "csk": K.swWzdCounterSink, "hole": K.swWzdHole}[kind]
    end = K.swEndCondThroughAll if through else K.swEndCondBlind
    f = doc.FeatureManager.HoleWizard5(gt, standard if standard is not None else K.swStandardAnsiMetric, fastener, size,
                                       end, -1, (depth or 0) / 1e3, -1, *([-1.0] * 12), "", False, True, True, True, True, False)
    if f is None:
        raise SwxError("HoleWizard5 failed (check size text and fastener type with swdoc.py IFeatureManager HoleWizard5)")
    f = cast(f, "IFeature")
    if len(pts) > 1:                       # extra positions: add points to the hole's position sketch
        sub = cast(f.GetFirstSubFeature(), "IFeature")
        sk = edit_sketch(doc, sub.Name)
        for q in pts[1:]:
            x, y = sk.to_sketch(*q)
            if sk.m.CreatePoint(x / 1e3, y / 1e3, 0) is None:
                raise SwxError("could not add hole position %s" % (q,))
        sk.close()
        doc.ForceRebuild3(False)
    return f


def rib(doc, sketch, thickness, flip=False):
    """Rib from an open-profile sketch, thickness mm, both sides of the sketch, extruded normal to
    the sketch plane. The material direction is a coin toss: if no feature appears, call again with
    flip=True. Returns the new IFeature; check the volume gain against a hand estimate."""
    before = {f.Name for f in features(doc)}
    clear(doc)
    select(doc, sketch, "SKETCH")
    doc.FeatureManager.InsertRib(True, False, thickness / 1e3, 0, flip, False, False, 0.0, True, False)
    new = [f for f in features(doc) if f.Name not in before and f.GetTypeName2() == "Rib"]
    if not new:
        raise SwxError("rib not created - try flip=%s, or the open profile does not reach the walls" % (not flip))
    return new[-1]


def rollback(doc, before=None):
    """Move the rollback bar to just before the named feature (new features are then inserted
    there); rollback(doc) with no name moves it back to the end. Always roll forward when done."""
    fm = doc.FeatureManager
    ok = fm.EditRollback(K.swMoveRollbackBarToBeforeFeature, before) if before else fm.EditRollback(K.swMoveRollbackBarToEnd, "")
    if not ok:
        raise SwxError("rollback failed (%r)" % before)


def reorder(doc, name, after):
    """Move feature `name` to just after feature `after` in the tree (parents must stay above children)."""
    if not doc.Extension.ReorderFeature(name, after, K.swMoveAfter):
        raise SwxError("could not reorder %s after %s" % (name, after))
    doc.ForceRebuild3(False)


def delete_feature(doc, name, with_sketch=True):
    """Delete a feature (and its absorbed sketch). Children that depended on it will error or vanish."""
    clear(doc)
    feature(doc, name).Select2(False, 0)
    if not doc.Extension.DeleteSelection2(K.swDelete_Absorbed if with_sketch else 0):
        raise SwxError("could not delete %r" % name)
    doc.ForceRebuild3(False)


def features(doc):
    """All features in tree order (typed IFeature), including sketches absorbed by features."""
    out, seen = [], set()

    def walk(f, depth):
        while f is not None:
            f = cast(f, "IFeature")
            key = (f.Name, f.GetTypeName2())
            if key not in seen:
                seen.add(key)
                out.append(f)
                walk(f.GetFirstSubFeature(), depth + 1)
            f = f.GetNextSubFeature() if depth else f.GetNextFeature()

    walk(doc.FirstFeature(), 0)
    return out


def feature(doc, name):
    try:                                           # direct lookup: fast on large trees
        t = doc.GetType()
        owner = cast(doc, "IPartDoc") if t == K.swDocPART else cast(doc, "IAssemblyDoc") if t == K.swDocASSEMBLY else None
        f = owner.FeatureByName(name) if owner is not None else None
        if f is not None:
            return cast(f, "IFeature")
    except Exception:
        pass
    for f in features(doc):
        if f.Name == name:
            return f
    raise SwxError("no feature named %r" % name)


def feature_tree(doc):
    """[(name, type, suppressed, error_code)] - print this to understand a provided model."""
    rows = []
    for f in features(doc):
        try:
            sup = bool(f.IsSuppressed2(K.swThisConfiguration, None)[0])  # array of bools
        except Exception:
            sup = None
        rows.append((f.Name, f.GetTypeName2(), sup, _errcode(f)))
    return rows


def _errcode(f):
    try:
        r = f.GetErrorCode2(False)
        return r[0] if isinstance(r, tuple) else r
    except Exception:
        return None


def feature_errors(doc):
    """Features whose rebuild error code is non-zero. Must be [] before you trust mass properties."""
    return [(n, t, e) for (n, t, s, e) in feature_tree(doc) if e]


def suppress(doc, name, suppressed=True):
    """Suppress/unsuppress a feature (or mate) in the ACTIVE configuration only."""
    f = feature(doc, name)
    f.SetSuppression2(K.swSuppressFeature if suppressed else K.swUnSuppressFeature, K.swThisConfiguration, None)


# ----------------------------------------------------------------------------- dimensions / equations
def dims(doc):
    """{full_name: value} for every driving dimension, e.g. {'D1@Sketch1@Part1.SLDPRT': 50.0}.
    Linear values in mm, angular in degrees, counts as numbers."""
    out = {}
    for f in features(doc):
        dd = f.GetFirstDisplayDimension()
        while dd is not None:
            dd = cast(dd, "IDisplayDimension")
            d = cast(dd.GetDimension2(0), "IDimension")
            if d is not None:
                out[d.FullName] = _dimval(d)
            dd = f.GetNextDisplayDimension(dd)
    return out


def _dimval(d):
    t = d.GetType()
    v = d.GetSystemValue2("")
    if t == K.swDimensionParamTypeDoubleAngular:
        return math.degrees(v)
    if t == K.swDimensionParamTypeDoubleLinear:
        return v * 1e3
    return v


def set_dim(doc, name, value, all_configs=False):
    """Set a dimension like 'D1@Sketch1' (mm / degrees / count). Call rebuild(doc) afterwards."""
    d = cast(doc.Parameter(name), "IDimension")
    if d is None:
        raise SwxError("no dimension %r - list them with dims(doc)" % name)
    t = d.GetType()
    v = math.radians(value) if t == K.swDimensionParamTypeDoubleAngular else (
        value / 1e3 if t == K.swDimensionParamTypeDoubleLinear else value)
    r = d.SetSystemValue3(v, K.swSetValue_InAllConfigurations if all_configs else K.swSetValue_InThisConfiguration, None)
    if r != K.swSetValue_Successful:
        raise SwxError("set_dim %s failed with swSetValueReturnStatus %s (driven by an equation?)" % (name, r))


def equations(doc):
    """[(index, text, value, global?)] for all equations and global variables."""
    em = cast(doc.GetEquationMgr(), "IEquationMgr")
    return [(i, em.Equation(i), em.Value(i), bool(em.GlobalVariable(i))) for i in range(em.GetCount())]


def add_equation(doc, text):
    """Add an equation or global variable: '"A" = 12' or '"D1@Sketch1" = "A" * 2'. Rebuilds."""
    em = cast(doc.GetEquationMgr(), "IEquationMgr")
    if em.Add2(-1, text, True) < 0:
        raise SwxError("equation rejected: %s" % text)
    em.EvaluateAll()
    doc.ForceRebuild3(False)


def set_global(doc, name, value):
    """Create or change a global variable, then rebuild. value may be a number or expression text."""
    em = cast(doc.GetEquationMgr(), "IEquationMgr")
    text = '"%s" = %s' % (name, value)
    for i in range(em.GetCount()):
        if em.Equation(i).split("=")[0].strip().strip('"') == name:
            em.SetEquation(i, text)
            break
    else:
        if em.Add2(-1, text, True) < 0:
            raise SwxError("equation rejected: %s" % text)
    em.EvaluateAll()
    doc.ForceRebuild3(False)
    got = [e for e in equations(doc) if e[1].split("=")[0].strip().strip('"') == name]
    if not got or got[0][1].replace(" ", "") != text.replace(" ", ""):
        raise SwxError("global %s not set; equations now: %s" % (name, equations(doc)))


# ----------------------------------------------------------------------------- configurations
def configs(doc):
    return list(doc.GetConfigurationNames() or ())


def active_config(doc):
    return cast(doc.GetActiveConfiguration(), "IConfiguration").Name


def show_config(doc, name):
    if active_config(doc) != name and not doc.ShowConfiguration2(name):
        raise SwxError("no configuration %r; have %s" % (name, configs(doc)))
    doc.ForceRebuild3(False)


def add_config(doc, name):
    """Add a configuration copied from the active one and activate it. Dimension changes made with
    set_dim() then apply to it alone. NOTE: a feature created later, while some configuration is
    active, comes in SUPPRESSED in all other configurations - after adding features, walk every
    configuration (show_config + feature_tree) and fix suppression states."""
    c = doc.AddConfiguration3(name, "", "", 0)
    if c is None:
        raise SwxError("could not add configuration %r" % name)
    show_config(doc, name)
    return name


# ----------------------------------------------------------------------------- measurement
def set_density(doc, g_per_cm3):
    doc.Extension.SetUserPreferenceDouble(K.swMaterialPropertyDensity, 0, g_per_cm3 * 1e3)


def set_material(doc, name, database="SOLIDWORKS Materials"):
    """e.g. set_material(doc, 'AISI 1020') / '1060 Alloy' / 'Alloy Steel'. Applies to the active config."""
    cast(doc, "IPartDoc").SetMaterialPropertyName2("", database, name)
    got = cast(doc, "IPartDoc").GetMaterialPropertyName2("", "")
    got = got[0] if isinstance(got, tuple) else got
    if (got or "").lower() != name.lower():
        raise SwxError("material %r not applied (got %r) - check the exact library name" % (name, got))


def mass_props(doc, coordsys=None):
    """Mass properties of the active doc/config: volume mm^3, mass g, area mm^2, density g/cm^3,
    com (x, y, z) mm - in the model origin frame, or in the named coordinate system if given.
    'mass_overridden' (parts only) is True when the file carries an ASSIGNED mass or
    centre of mass - then suppressing or editing features does not move the part's reported centre
    of mass at all. An assigned mass ALONE (centre of mass left as calculated) is not flagged: compare
    'density_g_cm3' with the material's. Supplied parts sometimes do this; it is legitimate, report it, do not "fix" it. Uses IMassProperty2: the older IMassProperty returns the
    computed instead of the assigned mass depending on the order its properties are read."""
    mp = cast(doc.Extension.CreateMassProperty2(), "IMassProperty2")
    if mp is None:
        raise SwxError("no mass properties (no solid body?)")
    mp.UseSystemUnits = True
    if coordsys:
        xf = doc.Extension.GetCoordinateSystemTransformByName(coordsys)
        if xf is None:
            raise SwxError("no coordinate system %r" % coordsys)
        if not mp.SetCoordinateSystem(xf):
            raise SwxError("could not apply coordinate system %r" % coordsys)
    if not mp.Recalculate():
        raise SwxError("mass property calculation failed")
    mass, vol = mp.Mass, mp.Volume
    c = mp.CenterOfMass
    over = False                      # assigned mass / centre of mass: compare with the plain geometry
    try:
        if doc.GetType() == K.swDocPART:
            bs = bodies(doc)
            if len(bs) == 1:
                g = bs[0].GetMassProperties(mp.Density if mp.Density else 1000.0)   # cx, cy, cz, volume, area, mass...
                over = (math.dist(g[0:3], c) > 1e-6 or abs(g[5] - mass) > 1e-9 * max(mass, 1e-9))
    except Exception:
        pass
    if not over and doc.GetType() == K.swDocPART:         # only the mass assigned: the density above adapts to it
        try:
            o = cast(mp.GetOverrideOptions(), "IMassPropertyOverrideOptions")
            over = bool(o.OverrideMass or o.OverrideCenterOfMass or o.OverrideMomentsOfInertia)
        except Exception:
            pass
    return {"volume_mm3": vol * 1e9, "mass_g": mass * 1e3, "area_mm2": mp.SurfaceArea * 1e6,
            "density_g_cm3": mp.Density / 1e3, "com_mm": tuple(v * 1e3 for v in c), "mass_overridden": over}


def bodies(src, kind="solid"):
    """Solid bodies of a part document, or of an assembly component (IComponent2).
    kind="surface": the surface (sheet) bodies instead; kind="all": both."""
    bt = {"solid": K.swSolidBody, "surface": K.swSheetBody, "all": K.swAllBodies}[kind]
    if isinstance(src, swm.IComponent2):
        r = src.GetBodies3(bt, None)
        r = r[0] if isinstance(r, tuple) and r and isinstance(r[0], (tuple, list)) else r
        return casts(r, "IBody2")
    return casts(cast(src, "IPartDoc").GetBodies2(bt, True), "IBody2")


def _extremes(b, lo, hi, rot=None, org=None):
    for i in range(3):
        for sgn in (1, -1):
            v = [0, 0, 0]
            v[i] = sgn
            if rot is not None:                    # direction in the component's own frame
                v = [sum(rot[k][j] * v[j] for j in range(3)) for k in range(3)]
            r = b.GetExtremePoint(v[0], v[1], v[2], 0, 0, 0)
            if not r[0]:
                raise SwxError("GetExtremePoint failed")
            if rot is None:
                c = r[1 + i] * 1e3
            else:                                  # back to the assembly frame: p = R^T-rows . q + origin
                c = sum(rot[k][i] * r[1 + k] for k in range(3)) * 1e3 + org[i]
            if sgn > 0:
                hi[i] = max(hi[i], c)
            else:
                lo[i] = min(lo[i], c)


def bbox(doc):
    """Exact extents of all solid bodies along X, Y, Z: ((xmin, ymin, zmin), (xmax, ymax, zmax)) mm.
    On an ASSEMBLY document: of the solid bodies of every unsuppressed part component, in
    assembly axes."""
    lo, hi = [1e99] * 3, [-1e99] * 3
    if doc.GetType() == K.swDocASSEMBLY:
        for c in components(doc, top_only=False):
            try:
                bs = bodies(c)
            except Exception:
                bs = []
            if not bs or c.GetSuppression2() == 0:
                continue
            rot, org = comp_transform(c)                             # rows = component axes in assembly axes
            for b in bs:
                _extremes(b, lo, hi, rot, org)
        if lo[0] > hi[0]:
            raise SwxError("no solid bodies in the assembly (resolve lightweight components first)")
        return tuple(lo), tuple(hi)
    for b in bodies(doc):
        _extremes(b, lo, hi)
    return tuple(lo), tuple(hi)


def face_desc(f):
    """Descriptor dict of one face object (same keys as faces())."""
    f = cast(f, "IFace2")
    s = cast(f.GetSurface(), "ISurface")
    bx = f.GetBox()
    d = {"obj": f, "area": f.GetArea() * 1e6,
         "box": (tuple(v * 1e3 for v in bx[:3]), tuple(v * 1e3 for v in bx[3:]))}   # box may be loose on curved faces
    if s.IsPlane():
        p = s.PlaneParams
        d.update(type="plane", normal=tuple(round(v, 9) for v in f.Normal), point=tuple(v * 1e3 for v in p[3:6]))
    elif s.IsCylinder():
        p = s.CylinderParams
        d.update(type="cylinder", origin=tuple(v * 1e3 for v in p[0:3]), axis=tuple(round(v, 9) for v in p[3:6]),
                 radius=p[6] * 1e3)
    elif s.IsCone():
        d.update(type="cone")
    elif s.IsSphere():
        p = s.SphereParams
        d.update(type="sphere", origin=tuple(v * 1e3 for v in p[0:3]), radius=p[3] * 1e3)
    elif s.IsTorus():
        d.update(type="torus")
    else:
        d.update(type="other")
    return d


def faces(doc, kind="solid"):
    """(doc may also be an assembly component: geometry is then in the COMPONENT's own frame -
    map points with comp_to_asm(); the face objects are directly usable in mate()/measure().)
    [dict] one per face: obj, type ('plane'|'cylinder'|'cone'|'sphere'|'torus'|'other'), area,
    box (lo, hi), plus normal & point (planes, outward normal) or axis, origin, radius (cylinders).
    kind="surface" / "all": faces of the surface bodies / of every body (default: solid bodies only)."""
    return [face_desc(f) for b in bodies(doc, kind) for f in b.GetFaces()]


def edges(doc, kind="solid"):
    """(doc may also be an assembly component, see faces().)
    [dict] one per edge: obj, type ('line'|'circle'|'other'), p1, p2, mid (mm), length,
    plus center, axis, radius for circular edges (full circles have p1 == p2). 'mid' is None when
    it cannot be evaluated reliably - then select by adjacent faces (pick_edges) instead.
    kind="surface" / "all": edges of the surface bodies / of every body; each dict then also has
    'body' (the body's name)."""
    if kind == "solid":
        return [_edge_desc(e) for b in bodies(doc) for e in casts(b.GetEdges(), "IEdge")]
    out = []
    for b in bodies(doc, kind):
        for e in casts(b.GetEdges() or (), "IEdge"):
            d = _edge_desc(e)
            d["body"] = b.Name
            out.append(d)
    return out


def _edge_desc(e):
    c = cast(e.GetCurve(), "ICurve")
    cp = e.GetCurveParams2()                      # x0,y0,z0, x1,y1,z1, u0, u1, ...
    p1, p2 = tuple(v * 1e3 for v in cp[0:3]), tuple(v * 1e3 for v in cp[3:6])
    d = {"obj": e, "p1": p1, "p2": p2, "mid": None}
    ev = lambda u: tuple(v * 1e3 for v in c.Evaluate2(u, 0)[:3])
    best = None
    for u0, u1 in ((cp[6], cp[7]), (-cp[7], -cp[6])):    # edge sense opposite to curve -> negated parameters
        try:
            a, b = ev(u0), ev(u1)
            err = min(math.dist(a, p1) + math.dist(b, p2), math.dist(a, p2) + math.dist(b, p1))
        except Exception:
            continue
        if best is None or err < best[0]:
            best = (err, u0, u1)
    if best is not None:
        _, u0, u1 = best
        d["length"] = c.GetLength3(min(u0, u1), max(u0, u1)) * 1e3
        if best[0] < 1e-3:
            d["mid"] = ev((u0 + u1) / 2.0)
    if c.IsLine():
        d["type"] = "line"
        d["mid"] = tuple((a + b) / 2.0 for a, b in zip(p1, p2))
        d["length"] = math.dist(p1, p2)
    elif c.IsCircle():
        p = c.CircleParams
        d.update(type="circle", center=tuple(v * 1e3 for v in p[0:3]), axis=tuple(round(v, 9) for v in p[3:6]),
                 radius=p[6] * 1e3)
    else:
        d["type"] = "other"
    return d


def edge_faces(doc):
    """Like edges(), plus 'faces': the descriptors of the two faces that meet at each edge.
    The most robust way to choose edges for fillets/chamfers: describe the two faces."""
    out = []
    for b in bodies(doc):
        for e in casts(b.GetEdges(), "IEdge"):
            d = _edge_desc(e)
            d["faces"] = tuple(face_desc(x) for x in (e.GetTwoAdjacentFaces2() or ()) if x is not None)
            out.append(d)
    return out


def pick_edges(doc, rules):
    """Edge dicts whose two adjacent faces satisfy (predA, predB) of any rule, in either order, e.g.
    pick_edges(doc, [(lambda f: is_plane(f, 2, 20), lambda f: is_cyl(f, 5))]) -> edges where the
    plane z=20 meets an R5 cylinder. Pass [e["obj"] for e in ...] to fillet()/chamfer()."""
    got = []
    for e in edge_faces(doc):
        if len(e["faces"]) != 2:
            continue
        a, b = e["faces"]
        if any((pa(a) and pb(b)) or (pa(b) and pb(a)) for pa, pb in rules):
            got.append(e)
    return got


def is_plane(f, axis=None, value=None, tol=1e-4):
    """Face dict is a plane (optionally: perpendicular to axis 0/1/2, optionally at coordinate value mm)."""
    if f["type"] != "plane":
        return False
    if axis is None:
        return True
    return near(abs(f["normal"][axis]), 1, 1e-6) and (value is None or near(f["point"][axis], value, tol))


def is_cyl(f, radius=None, axis=None, tol=1e-3):
    """Face dict is a cylinder (optionally of this radius, optionally parallel to axis 0/1/2)."""
    return (f["type"] == "cylinder" and (radius is None or near(f["radius"], radius, tol))
            and (axis is None or near(abs(f["axis"][axis]), 1, 1e-6)))


def find_faces(doc, pred, kind="solid"):
    return [f for f in faces(doc, kind) if pred(f)]


def find_edges(doc, pred, kind="solid"):
    return [e for e in edges(doc, kind) if pred(e)]


def near(a, b, tol=1e-3):
    """True when two numbers or two points (mm) agree within tol."""
    if isinstance(a, (int, float)):
        return abs(a - b) <= tol
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def measure(doc, objs):
    """Measure between/over selected entity objects. Returns dict with distance, normal distance,
    center distance, length, area, angle where SOLIDWORKS can compute them (mm, deg; -1 = n/a)."""
    clear(doc)
    for i, o in enumerate(objs):
        select_obj(doc, o, append=i > 0)
    m = cast(doc.Extension.CreateMeasure(), "IMeasure")
    m.ArcOption = 0
    if not m.Calculate(None):
        raise SwxError("measure failed for this selection")

    def g(v, k):
        return v * k if v not in (None, -1) else -1

    return {"distance": g(m.Distance, 1e3), "normal_distance": g(m.NormalDistance, 1e3),
            "center_distance": g(m.CenterDistance, 1e3), "length": g(m.Length, 1e3),
            "total_length": g(m.TotalLength, 1e3), "area": g(m.Area, 1e6), "total_area": g(m.TotalArea, 1e6),
            "angle_deg": g(m.Angle, 180 / math.pi), "delta": tuple(g(v, 1e3) for v in (m.DeltaX, m.DeltaY, m.DeltaZ))}


# ----------------------------------------------------------------------------- pictures
VIEWS = {"front": 1, "back": 2, "left": 3, "right": 4, "top": 5, "bottom": 6, "iso": 7, "trimetric": 8, "dimetric": 9}


def snapshot(doc, path, view="iso", size=(1400, 1000), box=None, hide_planes=True):
    """Save a PNG of the model in a standard view (shaded with edges). LOOK at it with Read.
    box=((x0, y0, z0), (x1, y1, z1)) mm zooms to that model-space region (detail shots; also the
    fix when zoom-to-fit clips the model at the picture edge)."""
    from PIL import Image
    path = os.path.abspath(path)
    activate(doc)
    if hide_planes:
        doc.Extension.SetUserPreferenceToggle(K.swDisplayPlanes, 0, False)
    doc.ShowNamedView2("", VIEWS[view])
    if box:
        # ViewZoomTo2 wants the region in VIEW space (model rotated by the view orientation), not in
        # model space: raw model coordinates only work in the front view and give an empty or
        # misplaced picture elsewhere (iso, top, back ...). Rotate the 8 corners, take their extent.
        o = cast(cast(doc.ActiveView, "IModelView").Orientation3, "IMathTransform").ArrayData
        cs = [(x, y, z) for x in (box[0][0], box[1][0]) for y in (box[0][1], box[1][1]) for z in (box[0][2], box[1][2])]
        tc = [[sum(c[i] * o[3 * i + j] for i in range(3)) / 1e3 for j in range(3)] for c in cs]
        lo = [min(c[j] for c in tc) for j in range(3)]
        hi = [max(c[j] for c in tc) for j in range(3)]
        doc.ViewZoomTo2(*lo, *hi)
    else:
        doc.ViewZoomtofit2()
        doc.ViewZoomout()                          # zoom-to-fit alone clips the model at the picture edge
    try:
        cast(doc.ActiveView, "IModelView").DisplayMode = K.swViewDisplayMode_ShadedWithEdges
    except Exception:
        pass
    doc.GraphicsRedraw2()
    bmp = os.path.splitext(path)[0] + ".bmp"
    if not doc.SaveBMP(bmp, size[0], size[1]):
        raise SwxError("SaveBMP failed")
    Image.open(bmp).save(path)
    os.remove(bmp)
    return path


def contact_sheet(doc, path, views=("front", "top", "right", "iso"), cell=(900, 650)):
    """One PNG with several labelled standard views side by side - compare it to the drawing.
    Use views=("front","back","left","right","top","bottom","iso") for a full check (~5 s per view)."""
    from PIL import Image, ImageDraw
    path = os.path.abspath(path)
    tiles = []
    for v in views:
        p = os.path.splitext(path)[0] + "_%s.png" % v
        snapshot(doc, p, v, cell)
        im = Image.open(p).convert("RGB")
        ImageDraw.Draw(im).text((12, 8), v.upper(), fill=(200, 0, 0))
        tiles.append(im.copy())
        im.close()
        os.remove(p)
    cols = 2 if len(tiles) > 1 else 1
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * cell[0], rows * cell[1]), "white")
    for i, im in enumerate(tiles):
        sheet.paste(im, ((i % cols) * cell[0], (i // cols) * cell[1]))
    sheet.save(path)
    return path


def desktop_screenshot(path):
    """Grab the whole screen - use when a COM call hangs or errors oddly (a dialog may be open)."""
    from PIL import ImageGrab
    ImageGrab.grab().save(path)
    return path


# ----------------------------------------------------------------------------- assemblies
def components(asm_doc, top_only=True):
    """Typed IComponent2 list. .Name2, .GetPathName(), .IsSuppressed(), .IsFixed(), .ReferencedConfiguration
    Component objects die when the assembly's configuration is switched: fetch them again."""
    return casts(cast(asm_doc, "IAssemblyDoc").GetComponents(top_only), "IComponent2")


def add_component(asm_doc, path, origin=(0.0, 0.0, 0.0), config="", fixed=False):
    """Insert a part/sub-assembly file with its ORIGIN at `origin` (mm, assembly frame) and its axes
    parallel to the assembly axes. fixed=True fixes it there (use for the base component - a
    component added through the API is otherwise floating). Returns typed IComponent2."""
    sw = app()
    if sw.GetOpenDocumentByName(path) is None:
        open_doc(path)
        activate(asm_doc)
    c = cast(asm_doc, "IAssemblyDoc").AddComponent5(path, K.swAddComponentConfigOptions_CurrentSelectedConfig, "",
                                                    bool(config), config, 0.0, 0.0, 0.0)   # the name is ignored unless the flag is True
    if c is None:
        raise SwxError("AddComponent5 failed for %s" % path)
    c = cast(c, "IComponent2")
    if config and c.ReferencedConfiguration != config:
        raise SwxError("component came in as configuration %r, not %r" % (c.ReferencedConfiguration, config))
    set_comp_transform(asm_doc, c, origin=origin)     # AddComponent5 centres the bounding box, not the origin
    if fixed:
        fix_component(asm_doc, c)
    return c


def set_comp_transform(asm_doc, comp, rot=((1, 0, 0), (0, 1, 0), (0, 0, 1)), origin=(0.0, 0.0, 0.0)):
    """Place a floating component: rot rows are the component's X, Y, Z axes expressed in the
    assembly frame; origin in mm. Mates still win at the next rebuild - use this to pre-position a
    part near its final pose so 'closest' mate alignment and flips come out as intended."""
    mu = cast(app().GetMathUtility(), "IMathUtility")
    data = [v for row in rot for v in row] + [origin[0] / 1e3, origin[1] / 1e3, origin[2] / 1e3, 1.0, 0, 0, 0]
    comp.Transform2 = mu.CreateTransform(dbl_array(data))
    asm_doc.GraphicsRedraw2()
    got = comp_transform(comp)[1]
    if not near(got, origin, 1e-6):
        raise SwxError("component did not move (fixed or fully mated?) - at %s" % (got,))


def component(asm_doc, name):
    """Find a component by instance name ('Lever-1') or by a unique prefix ('Lever')."""
    cs = components(asm_doc, top_only=False)
    hit = [c for c in cs if c.Name2 == name] or [c for c in cs if c.Name2.startswith(name)]
    if len(hit) != 1:
        raise SwxError("component %r matches %s; have %s" % (name, [c.Name2 for c in hit], [c.Name2 for c in cs]))
    return hit[0]


def fix_component(asm_doc, comp, fixed=True):
    """Fix (or float) a component. Components inserted through the API are NOT fixed automatically."""
    select_obj(asm_doc, comp)
    a = cast(asm_doc, "IAssemblyDoc")
    a.FixComponent() if fixed else a.UnfixComponent()
    clear(asm_doc)


def comp_transform(comp):
    """Component placement as (3x3 rotation rows-as-axes list, translation mm)."""
    d = cast(comp.Transform2, "IMathTransform").ArrayData
    return [d[0:3], d[3:6], d[6:9]], tuple(v * 1e3 for v in d[9:12])


def comp_to_asm(comp, p):
    """Map a point (mm) from the component's frame into the assembly frame."""
    r, t = comp_transform(comp)
    return tuple(p[0] * r[0][i] + p[1] * r[1][i] + p[2] * r[2][i] + t[i] for i in range(3))


MATE_TYPES = {"coincident": 0, "concentric": 1, "perpendicular": 2, "parallel": 3, "tangent": 4, "distance": 5,
              "angle": 6, "lock": 16}


def mate(asm_doc, a, b, kind="coincident", value=None, align="closest", flip=False):
    """Add a standard mate between two entities. a / b are face/edge/vertex objects taken from
    faces(comp)/edges(comp), or (name, type) tuples for reference geometry, e.g.
    ("Front Plane@Lever-1@Assem1", "PLANE"), ("Axis1@Pin-1@Assem1", "AXIS"), ("Point1@Origin@Lever-1@Assem1", "EXTSKETCHPOINT").
    kind: coincident | concentric | parallel | perpendicular | tangent | distance (value mm) | angle (value deg) | lock.
    align: 'aligned' | 'anti' | 'closest'. Returns the mate's IFeature. Check the result: rebuild(), then
    feature_errors() must be [] and the component must sit where the drawing shows (snapshot, comp_transform)."""
    before = {n for n, _, _ in mates(asm_doc)}
    clear(asm_doc)
    for i, o in enumerate((a, b)):
        if isinstance(o, tuple):
            select(asm_doc, o[0], o[1], append=i > 0, mark=1)
        else:
            select_obj(asm_doc, o, append=i > 0, mark=1)
    al = {"aligned": K.swMateAlignALIGNED, "anti": K.swMateAlignANTI_ALIGNED, "closest": K.swMateAlignCLOSEST}[align]
    dist = (value or 0.0) / 1e3 if kind == "distance" else 0.0
    ang = math.radians(value or 0.0) if kind == "angle" else 0.0
    m, err = cast(asm_doc, "IAssemblyDoc").AddMate5(MATE_TYPES[kind], al, flip, dist, dist, dist, 1, 1, ang, ang, ang,
                                                    False, False, 0, 0)
    clear(asm_doc)
    if m is None or err != K.swAddMateError_NoError:
        for n, _, _ in mates(asm_doc):          # a rejected mate can still be left in the tree: remove it
            if n not in before:
                try:
                    delete_feature(asm_doc, n)
                except SwxError:
                    pass
        why = {0: "unknown error", 2: "bad mate type", 3: "bad alignment", 4: "incorrect selections for this mate type",
               5: "would over-define the assembly (the freedom is already taken by another mate)", 6: "bad gear ratio"}
        raise SwxError("mate %s failed: %s" % (kind, why.get(err, err)))
    asm_doc.EditRebuild3()
    new = [n for n, _, _ in mates(asm_doc) if n not in before]
    return feature(asm_doc, new[-1]) if new else cast(asm_doc.Extension.GetLastFeatureAdded(), "IFeature")


def make_flexible(asm_doc, comp, flexible=True):
    """Solve a sub-assembly component as flexible (its internal freedoms move in the top assembly)."""
    want = K.swComponentFlexibleSolving if flexible else K.swComponentRigidSolving
    select_obj(asm_doc, comp)
    ok = cast(asm_doc, "IAssemblyDoc").CompConfigProperties6(K.swComponentFullyResolved, want, True, False, "",
                                                             False, False, 0)
    clear(asm_doc)
    asm_doc.EditRebuild3()
    if not ok or comp.Solving != want:
        raise SwxError("could not set solving of %s" % comp.Name2)


def plane_info(doc, name):
    """(origin mm, normal) of a reference plane feature of a part/assembly document, in that document's frame."""
    d = cast(cast(feature(doc, name).GetSpecificFeature2(), "IRefPlane").Transform, "IMathTransform").ArrayData
    return tuple(v * 1e3 for v in d[9:12]), tuple(round(v, 9) for v in d[6:9])


def mates(asm_doc):
    """[(name, type_name, suppressed)] of every mate feature."""
    return [(n, t, s) for (n, t, s, e) in feature_tree(asm_doc) if t.startswith("Mate") and t != "MateGroup"]


def component_masses(asm_doc):
    """[(component name, mass g)] for every part instance, and a check that they add up to the
    assembly mass. Provided parts may carry an OVERRIDDEN mass or a dummy density - the centre of
    mass follows whatever the files say, so look at this list before reasoning about balance."""
    rows = []
    for c in components(asm_doc, top_only=False):
        d = c.GetModelDoc2()
        if d is None or c.IsSuppressed():
            continue
        d = cast(d, "IModelDoc2")
        if d.GetType() != K.swDocPART:
            continue
        rows.append((c.Name2, mass_props(d)["mass_g"]))
    total = mass_props(asm_doc)["mass_g"]
    s = sum(m for _, m in rows)
    if abs(s - total) > 1e-6 * max(total, 1.0):
        rows.append(("!! sum of parts %.3f g != assembly %.3f g (config-specific or overridden mass?)" % (s, total), s - total))
    return rows


def mate_errors(asm_doc):
    """Mates (and the mate group) that currently fail to solve - fast, unlike feature_errors()."""
    out = []
    f = asm_doc.FirstFeature()
    while f is not None:
        f = cast(f, "IFeature")
        if f.GetTypeName2() == "MateGroup":
            if _errcode(f):
                out.append((f.Name, "MateGroup", _errcode(f)))
            m = f.GetFirstSubFeature()
            while m is not None:
                m = cast(m, "IFeature")
                if _errcode(m):
                    out.append((m.Name, m.GetTypeName2(), _errcode(m)))
                m = m.GetNextSubFeature()
        f = f.GetNextFeature()
    return out


def mate_entities(asm_doc, name):
    """What a mate connects: [(component name or None, entity type, params)] - use it to understand
    the driver mates and limit mates a provided assembly already contains."""
    m = cast(feature(asm_doc, name).GetSpecificFeature2(), "IMate2")
    out = []
    for i in range(m.GetMateEntityCount()):
        e = cast(m.MateEntity(i), "IMateEntity2")
        c = e.ReferenceComponent
        out.append((cast(c, "IComponent2").Name2 if c is not None else None, e.ReferenceType2,
                    tuple(round(v, 6) for v in (e.EntityParams or ()))))
    return out


def first_contact(asm_doc, apply, start, stop, step, tol=1e-6, pose_ok=None, ignore=(), log=print):
    """Find where a driven motion is first blocked ("move until collision").
    apply(v) must put the mechanism at driver value v (e.g. lambda v: set_dim(asm, "D1@Angle2", v))
    - this function rebuilds after it. Walks from start toward stop in `step` increments until the
    motion is blocked, then bisects to tol. Blocked means EITHER components interfere OR the mates
    can no longer be solved (a slot/limit mate or the mechanism running out of travel - also a
    legitimate end of travel). pose_ok() -> bool lets you assert the mechanism is still on the
    intended branch. ignore = frozensets of component-name pairs to skip (pre-existing overlaps).
    Returns (last_free_value, first_blocked_value, why) where why is ('interference', [(volume,
    [components], box)]) or ('mates', [failing mates]); the assembly is left at last_free_value.
    What blocks the motion is part of the result: report it and check it is what the picture shows.
    Each evaluation is slow on big assemblies and leaks memory: progress and memory go to `log`;
    save before calling and restart_sw(max_gb=4.5) between sweeps."""
    n = [0]

    def blocked(v):
        apply(v)
        asm_doc.EditRebuild3()
        n[0] += 1
        errs = mate_errors(asm_doc)
        if errs:
            why = ("mates", errs)
        else:
            if pose_ok is not None and not pose_ok():
                raise SwxError("mechanism left the intended pose at driver value %s" % v)
            hits = [h for h in interferences(asm_doc, boxes=True) if frozenset(h[1]) not in ignore]
            why = ("interference", hits) if hits else None
        if log:
            p = sw_process() if n[0] % 10 == 0 else None
            log("first_contact #%d v=%.9g %s%s" % (n[0], v, "BLOCKED " + why[0] if why else "free",
                                                  "  [SOLIDWORKS %.1f GB]" % p[1] if p else ""))
        return why

    w = blocked(start)
    if w:
        raise SwxError("already blocked at the start value: %s" % (w,))
    sgn = 1 if stop > start else -1
    free, v = start, start
    while True:
        v = v + sgn * abs(step)
        if sgn * (v - stop) > 0:
            raise SwxError("no contact between %s and %s" % (start, stop))
        w = blocked(v)
        if w:
            break
        free = v
    hit, found = v, w
    while abs(hit - free) > tol:
        mid = (free + hit) / 2.0
        w = blocked(mid)
        if w:
            hit, found = mid, w
        else:
            free = mid
    blocked(free)
    return free, hit, found


def interferences(asm_doc, coincident_as_interference=False, boxes=False):
    """Run interference detection on the whole assembly. Returns [(volume_mm3, [component names])];
    with boxes=True each item also carries the interference body's box (lo, hi) in assembly mm -
    this tells you WHERE two parts touch, i.e. which faces collide."""
    m = cast(cast(asm_doc, "IAssemblyDoc").InterferenceDetectionManager, "IInterferenceDetectionMgr")
    m.TreatCoincidenceAsInterference = coincident_as_interference
    m.TreatSubAssembliesAsComponents = False
    m.IncludeMultibodyPartInterferences = True
    out = []
    try:
        for it in casts(m.GetInterferences(), "IInterference"):
            row = (it.Volume * 1e9, [c.Name2 for c in casts(it.Components, "IComponent2")])
            if boxes:
                bx = [v * 1e3 for v in cast(it.GetInterferenceBody(), "IBody2").GetBodyBox()]
                row = row + ((tuple(bx[:3]), tuple(bx[3:])),)
            out.append(row)
    finally:
        m.Done()
    return out
