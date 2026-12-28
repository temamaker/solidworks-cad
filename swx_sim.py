"""swx_sim - SOLIDWORKS Simulation (linear static FEA) helpers for the swx library.

    from swx import *
    from swx_sim import *

Units of every helper here: mm, N, MPa (= N/mm^2), N.m for torques and moments, kg/m^3 for
density, strains dimensionless. Read modules/simulation.md first: workflow, the conventions that
were measured (not guessed), the API dead ends, and the verification checklist.
Every helper here was run against SOLIDWORKS Simulation 2025 (tests/test_sim.py).

Quick start
    sim_load()
    s = new_study(doc, "Static 1", results_dir=r"C:\\work\\results")
    material_custom(s, E=71000, nu=0.33, density=2700, yield_strength=280)
    fix(s, face_a)                                   # Fixed Geometry
    force(s, face_b, (0, -200, 0))                   # 200 N total, global -Y
    mesh(s, size=5)                                  # high quality, curvature-based
    run(s)
    print(probe(s, "UY", (400, 0, 0)), result_minmax(s, "VON"), equilibrium(s))
"""
import math
import os
import re
import time

import pythoncom
import win32com.client as wc
from win32com.client import gencache

from swx import *          # noqa: F401,F403
from swx import SW_DIR

ADDIN_DLL = os.path.join(SW_DIR, "Simulation", "cosworks.dll")
ADDIN_TLB = os.path.join(SW_DIR, "Simulation", "cosworks.tlb")
ADDIN_PROGID = "SldWorks.Simulation"

# ---- component names -> API codes
STRESS = {"SX": 0, "SY": 1, "SZ": 2, "TXY": 3, "TXZ": 4, "TYZ": 5, "P1": 6, "P2": 7, "P3": 8, "VON": 9, "INT": 10}
STRAIN = {"EPSX": 0, "EPSY": 1, "EPSZ": 2, "GMXY": 3, "GMXZ": 4, "GMYZ": 5, "ESTRN": 6, "SEDENS": 7, "ENERGY": 8,
          "E1": 9, "E2": 10, "E3": 11}
DISP = {"UX": 0, "UY": 1, "UZ": 2, "URES": 3}
# column of each component in the per-node arrays ICWResults.GetStress / GetStrain / GetTranslationalDisplacement
# return (column 0 is the node number). The shear columns come in the order of the component codes
# (XY, XZ, YZ) - NOT the "Txy, Tyz, Txz" order printed in the help remarks (measured, tests/test_sim.py).
_STRESS_COL = {"SX": 1, "SY": 2, "SZ": 3, "TXY": 4, "TXZ": 5, "TYZ": 6, "P1": 7, "P2": 8, "P3": 9, "VON": 10, "INT": 11}
_STRAIN_COL = {"EPSX": 1, "EPSY": 2, "EPSZ": 3, "GMXY": 4, "GMXZ": 5, "GMYZ": 6, "ESTRN": 7, "SEDENS": 8,
               "ENERGY": 9, "E1": 10, "E2": 11, "E3": 12}
_DISP_COL = {"UX": 1, "UY": 2, "UZ": 3, "URES": 4}
RESTRAINTS = {"fixed": 0, "immovable": 1, "symmetry": 2, "roller": 3, "hinge": 4, "reference": 5, "flat": 6,
              "cylindrical": 7, "spherical": 8}
MESHERS = {"standard": 0, "curvature": 1, "blended": 2}
MESH_TYPES = {"solid": 0, "midsurface": 1, "shell": 2, "mixed": 3, "beam": 4}
STUDY_KINDS = {"static": 0, "frequency": 1, "buckling": 2, "thermal": 3}          # swsAnalysisStudyType_e
_KIND_NAME = {v: k for k, v in STUDY_KINDS.items()}
_OPTIONS = {"static": ("StaticStudyOptions", "ICWStaticStudyOptions"), "frequency": ("FrequencyStudyOptions", "ICWFrequencyStudyOptions"),
            "buckling": ("BucklingStudyOptions", "ICWBucklingStudyOptions"), "thermal": ("ThermalStudyOptions", "ICWThermalStudyOptions")}
# thermal result components: column in ICWResults.GetThermalValues (column 0 = node number)
THERMAL = {"TEMP": 0, "GRADX": 1, "GRADY": 2, "GRADZ": 3, "GRADN": 4, "HFLUXX": 5, "HFLUXY": 6, "HFLUXZ": 7, "HFLUXN": 8}
_THERMAL_COL = {k: v + 1 for k, v in THERMAL.items()}
RUN_ERRORS = {1: "draft mesh incompatible with p-adaptive", 13: "elastic modulus EX not defined", 14: "EX must be > 0",
              15: "Poisson's ratio must be < 0.5", 19: "material is not defined", 20: "material not defined for one or more components",
              18: "material not defined for one or more shells", 21: "no solid body to process",
              22: "AUTHORIZATION FAILED for this analysis type (licence)", 23: "mesh not found - create the mesh first",
              24: "analysis failed (unstable model? check fixtures; read the .OUT file in the results folder)",
              25: "study does not exist", 30: "invalid loads / boundary conditions"}
MESH_ERRORS = {1: "no valid shells defined", 2: "no solid body to process", 3: "element size too small",
               4: "element size too large", 5: "specify a positive value", 6: "size scale factor must be 0.1-10",
               7: "tolerance scale factor must be 0.01-100"}

_tlb = None
cwm = None          # generated module of the Simulation type library (after _lib())
_names = {}
_cw = None


# ---------------------------------------------------------------- COM plumbing
def _lib():
    global _tlb, cwm
    if cwm is None:
        _tlb = pythoncom.LoadTypeLib(ADDIN_TLB)
        la = _tlb.GetLibAttr()
        cwm = gencache.EnsureModule(la[0], la[1], la[3], la[4])
    return cwm


def _memids(iface):
    if iface not in _names:
        ti = _tlb.GetTypeInfoOfGuid(getattr(_lib(), iface).CLSID)
        m = {}
        for i in range(ti.GetTypeAttr().cFuncs):
            fd = ti.GetFuncDesc(i)
            m[fd.memid] = ti.GetNames(fd.memid)[0]
        _names[iface] = m
    return _names[iface]


class _Remap:
    """Stands in for the raw IDispatch of a Simulation object. The member IDs the Simulation add-in
    answers to at run time are NOT the ones written in cosworks.tlb for many interfaces
    (ICWMaterial.SetPropertyByName2 is 34 in the type library and 20 in the running add-in), so an
    early-bound pywin32 class calls the wrong member ('Invalid number of parameters', 'The server
    threw an exception', or silently something else). This looks every member up by NAME on the
    live object and forwards the call - typed argument handling from the type library, correct
    member from the object."""

    def __init__(self, raw, iface):
        self.raw, self.iface, self.map = raw, iface, {}

    def _id(self, dispid):
        if dispid not in self.map:
            self.map[dispid] = self.raw.GetIDsOfNames(_memids(self.iface)[dispid])
        return self.map[dispid]

    def InvokeTypes(self, dispid, *a):
        return self.raw.InvokeTypes(self._id(dispid), *a)

    def Invoke(self, dispid, *a):
        return self.raw.Invoke(self._id(dispid), *a)

    def __getattr__(self, n):
        return getattr(self.raw, n)


def cwi(obj, iface):
    """Type a Simulation COM object: cwi(study.Mesh, "ICWMesh"). ALWAYS use this (never the classes
    of the generated module directly, never a bare returned object): see _Remap. Methods take
    parentheses, properties do not, [out] arguments are passed as 0/None and come back in the
    returned tuple - exactly like swx.cast for the SOLIDWORKS API. Objects RETURNED by a method are
    again untyped: wrap each with cwi(..., "ICW...")."""
    if obj is None:
        return None
    raw = getattr(obj, "_oleobj_", obj)
    raw = getattr(raw, "raw", raw)
    return getattr(_lib(), iface)(_Remap(raw, iface))


def _raw(o):
    """Raw IDispatch of a swx object / face dict / cwi object, for passing INTO Simulation calls."""
    if isinstance(o, dict):
        o = o["obj"]
    r = getattr(o, "_oleobj_", o)
    return getattr(r, "raw", r)


def _ents(x):
    """One entity or a list of them (face/edge dicts from swx, typed objects) -> list of raw objects.
    Simulation wants entity ARRAYS as plain Python lists (a VARIANT array raises 'Memory is locked')."""
    if x is None:
        return []
    if isinstance(x, (list, tuple)):
        return [_raw(o) for o in x]
    return [_raw(x)]


def _ref(doc, ref):
    """Direction reference: a plane/axis NAME ('Front Plane', 'Axis1'), or a face/edge object/dict."""
    if ref is None:
        return None
    if isinstance(ref, str):
        try:
            return _raw(feature(doc, ref))
        except SwxError:
            # localized templates name the standard planes differently ('Face', 'Dessus', 'Droite',
            # 'Plan de face' ...): the first three reference planes of the tree are Front, Top, Right
            i = _STD_PLANES.get(ref.strip().lower())
            if i is None:
                raise
            pl = [f for f in features(doc) if f.GetTypeName2() == "RefPlane"]
            if len(pl) < 3:
                raise
            return _raw(pl[i])
    return _raw(ref)


_STD_PLANES = {"front plane": 0, "top plane": 1, "right plane": 2}


# ---------------------------------------------------------------- add-in
def sim_loaded():
    return app().GetAddInObject(ADDIN_PROGID) is not None


def sim_load():
    """Load the SOLIDWORKS Simulation add-in for this session (no effect on the 'load at start-up'
    setting: after a restart of SOLIDWORKS it must be loaded again) and return ICosmosWorks.
    Raises SwxError when the add-in cannot be loaded."""
    global _cw
    sw = app()
    o = sw.GetAddInObject(ADDIN_PROGID)
    if o is None:
        r = sw.LoadAddIn(ADDIN_DLL)          # 0 loaded, 2 already loaded, -1 / 1 failed
        o = sw.GetAddInObject(ADDIN_PROGID)
        if o is None:
            raise SwxError("SOLIDWORKS Simulation add-in did not load (LoadAddIn -> %s): not installed or no licence" % r)
    _lib()
    # the add-in callback object itself only works late bound
    _cw = cwi(wc.dynamic.Dispatch(getattr(o, "_oleobj_", o)).CosmosWorks, "ICosmosWorks")
    return _cw


def sim_unload():
    """Unload the add-in (studies stay in the saved document)."""
    global _cw
    _cw = None
    return app().UnloadAddIn(ADDIN_DLL)


def _cosmos():
    global _cw
    if _cw is None or not sim_loaded():
        sim_load()
    return _cw


def _mgr(doc):
    activate(doc)
    ad = cwi(_cosmos().ActiveDoc, "ICWModelDoc")
    if ad is None:
        raise SwxError("Simulation has no active document")
    return cwi(ad.StudyManager, "ICWStudyManager")


# ---------------------------------------------------------------- studies
class Study:
    """A static study. s.cw is the typed ICWStudy; s.doc the model document. Keeps a record of the
    loads applied through these helpers (s.loads) for the equilibrium check, and caches of the
    mesh and result arrays (dropped by mesh() / run())."""

    def __init__(self, doc, cw, results_dir=None):
        self.doc, self.cw, self.name = doc, cw, cw.Name
        self.results_dir = results_dir
        self.loads, self.yields, self._c, self._k = [], {}, {}, {}
        self.solve_seconds = self.mesh_seconds = None
        try:
            self.kind = _KIND_NAME.get(cw.AnalysisType, "static")       # 'static' | 'frequency' | 'buckling' | 'thermal'
        except Exception:
            self.kind = "static"
        self.step = 1                   # result step the readers use: mode number / time step (set_step)
        self.loads_known = True         # False once a load was edited and its record could not be updated

    def _get(self, attr, iface):
        # Manager objects are fetched once and KEPT: an object obtained from a manager dies with
        # it (ICWSolidBody.GetDefaultMaterial throws 'The server threw an exception' once the
        # ICWSolidManager / ICWSolidComponent it came from has been released by Python).
        if attr not in self._k:
            self._k[attr] = cwi(getattr(self.cw, attr), iface)
        return self._k[attr]

    lbc = property(lambda self: self._get("LoadsAndRestraintsManager", "ICWLoadsAndRestraintsManager"))
    cwmesh = property(lambda self: self._get("Mesh", "ICWMesh"))
    results = property(lambda self: self._get("Results", "ICWResults"))
    options = property(lambda self: self._get(*_OPTIONS[self.kind]))
    solids = property(lambda self: self._get("SolidManager", "ICWSolidManager"))
    contacts = property(lambda self: self._get("ContactManager", "ICWContactManager"))

    def __repr__(self):
        return "<Study %r of %s>" % (self.name, self.doc.GetTitle())


def studies(doc):
    """Names of the Simulation studies in the document."""
    m = _mgr(doc)
    return [cwi(m.GetStudy(i), "ICWStudy").Name for i in range(m.StudyCount)]


def get_study(doc, name):
    """Study object for an existing study (loads recorded for equilibrium() are not known for it)."""
    m = _mgr(doc)
    for i in range(m.StudyCount):
        st = cwi(m.GetStudy(i), "ICWStudy")
        if st.Name == name:
            m.ActiveStudy = i
            s = Study(doc, st)
            try:
                s.results_dir = s.options.ResultFolder
            except Exception:
                pass
            return s
    raise SwxError("no study %r; have %s" % (name, studies(doc)))


def new_study(doc, name="Static 1", mesh_type="solid", results_dir=None, large_displacement=False, solver=None,
              kind="static"):
    """Create a study and return a Study. kind: 'static' (linear static, default), 'frequency',
    'buckling', 'thermal' (steady state until thermal_options(s, transient=True)). The document
    must be SAVED first (results are written next to it unless results_dir is given - give one,
    the result files are large).
    mesh_type: 'solid' (default), 'shell' (surface bodies / sheet metal), 'beam' (weldment
    structural members), 'mixed'. solver: None = automatic, 1 Direct Sparse, 2 FFEPlus, 7 Intel."""
    if not doc.GetPathName():
        raise SwxError("save the document before creating a study")
    if "." in name:
        raise SwxError("study name %r contains '.': CreateNewStudy3 refuses it (error 2) - use '_' or 'p'" % name)
    m = _mgr(doc)
    st, err = m.CreateNewStudy3(name, STUDY_KINDS[kind], MESH_TYPES[mesh_type], 0)
    if st is None or err:
        raise SwxError("CreateNewStudy3 failed: swsStudyError_e=%s (2 = name exists/invalid, 1 = no solid body)" % err)
    s = Study(doc, cwi(st, "ICWStudy"))
    o = s.options
    if results_dir:
        os.makedirs(results_dir, exist_ok=True)
        o.ResultFolder = results_dir
    s.results_dir = o.ResultFolder
    if s.kind == "static":
        o.LargeDisplacement2 = bool(large_displacement)
    if solver is not None:
        o.SolverType = solver
    return s


def delete_study(doc, name):
    _mgr(doc).DeleteStudy(name)


def duplicate_study(s, new_name, with_mesh=True, config=None):
    """Copy a study with its materials, fixtures, loads, contacts, mesh controls (and mesh). Use it
    for design-scenario style reruns: duplicate, change one thing (set_load_value, a mesh size, a
    material), run. The load record for equilibrium() is copied too."""
    m = _mgr(s.doc)
    st, err = m.DuplicateStudy2(s.name, new_name, config or s.cw.ConfigurationName, 0, bool(with_mesh), False, 0)
    if st is None or err:
        raise SwxError("DuplicateStudy2 failed: swsDuplicateStudyError_e=%s" % err)
    d = Study(s.doc, cwi(st, "ICWStudy"), s.results_dir)
    d.loads = [dict(l) for l in s.loads]
    d.loads_known = s.loads_known
    d.yields = dict(s.yields)
    if s.results_dir:
        d.options.ResultFolder = s.results_dir
    return d


# ---------------------------------------------------------------- materials
def solid_bodies(s):
    """[{'component', 'name', 'obj' (ICWSolidBody)}] of the study's solid bodies."""
    if "bodies" in s._k:
        return s._k["bodies"]
    out = []
    sm = s.solids
    for i in range(sm.ComponentCount):
        c, e = sm.GetComponentAt(i, 0)
        c = cwi(c, "ICWSolidComponent")
        for j in range(c.SolidBodyCount):
            b, e = c.GetSolidBodyAt(j, 0)
            b = cwi(b, "ICWSolidBody")
            # 'parent' keeps the component object alive: the body object dies with it
            out.append({"component": c.ComponentName, "name": b.SolidBodyName, "obj": b, "parent": c})
    s._k["bodies"] = out
    return out


def _pick_bodies(s, bodies_):
    allb = solid_bodies(s)
    if bodies_ is None:
        return allb
    if isinstance(bodies_, (str, int)):
        bodies_ = [bodies_]
    out = []
    for k in bodies_:
        if isinstance(k, dict):                      # an entry of solid_bodies(s) itself
            got = [k]
        else:
            got = [allb[k]] if isinstance(k, int) else [b for b in allb if k in b["name"] or k in b["component"]]
        if not got:
            raise SwxError("no solid body matching %r in %s" % (k, [(b["component"], b["name"]) for b in allb]))
        out += got
    return out


def _fill_material(m, E=None, nu=None, density=None, yield_strength=None, tensile_strength=None, name="Custom",
                   alpha=None, conductivity=None, specific_heat=None):
    m.MaterialUnits = 0                          # SI: Pa, kg/m^3
    m.MaterialName = name
    m.ModelType = 0                              # linear elastic isotropic
    if E is not None:
        m.SetPropertyByName2("EX", E * 1e6, False)
        if nu is not None:
            m.SetPropertyByName2("GXY", E * 1e6 / (2 * (1 + nu)), False)
    if nu is not None:
        m.SetPropertyByName2("NUXY", nu, False)
    for key, val, f in (("DENS", density, 1.0), ("SIGYLD", yield_strength, 1e6), ("SIGXT", tensile_strength, 1e6),
                        ("ALPX", alpha, 1.0), ("KX", conductivity, 1.0), ("C", specific_heat, 1.0)):
        if val is not None:
            m.SetPropertyByName2(key, val * f, False)
    return m


def material_custom(s, E=None, nu=None, density=None, yield_strength=None, tensile_strength=None, name="Custom", bodies=None,
                    alpha=None, conductivity=None, specific_heat=None):
    """Linear elastic isotropic material from numbers: E, strengths in MPa, density kg/m^3, alpha
    (thermal expansion) 1/K, conductivity W/(m.K), specific_heat J/(kg.K). Applied
    to every solid body, or to bodies= (indices into solid_bodies(s), or substrings of the body /
    component name). Returns the properties read back from the first body (material_props).
    A thermal study needs only conductivity (+ density and specific_heat when transient): E and
    nu may then be left None."""
    done = _pick_bodies(s, bodies)
    for b in done:
        m = cwi(b["obj"].GetDefaultMaterial(), "ICWMaterial")
        _fill_material(m, E, nu, density, yield_strength, tensile_strength, name, alpha, conductivity, specific_heat)
        err = b["obj"].SetSolidBodyMaterial(_raw(m))
        if err:
            raise SwxError("SetSolidBodyMaterial failed (%s) on %s" % (err, b["name"]))
        # keyed by component AND body: in an assembly every part's body is 'SolidBody 1(Boss-Extrude1)'
        s.yields[(b["component"], b["name"])] = yield_strength
    return material_props(s, done[0])


def material_library(s, name, bodies=None, library=None):
    """Library material by name ('AISI 1020', '6061-T6 (SS)', 'Alloy Steel') on all / some bodies."""
    lib = library or os.path.join(SW_DIR, "lang", "english", "sldmaterials", "solidworks materials.sldmat")
    done = _pick_bodies(s, bodies)
    for b in done:
        if not b["obj"].SetLibraryMaterial2(lib, name):
            raise SwxError("SetLibraryMaterial2(%r) failed on %s - exact library name needed" % (name, b["name"]))
    for b in done:
        s.yields[(b["component"], b["name"])] = material_props(s, b).get("yield")
    return material_props(s, done[0])


def material_props(s, body=0):
    """{'name', 'E', 'nu', 'G', 'density', 'yield', 'tensile'} (MPa, kg/m^3) of the material the STUDY
    uses for a body (index, name / component-name substring, or an entry of solid_bodies(s)). In an
    assembly the body names repeat ('SolidBody 1(Boss-Extrude1)' in every part): give the component name."""
    b = _pick_bodies(s, [body])[0]
    m = cwi(b["obj"].GetSolidBodyMaterial(), "ICWMaterial")
    if m is None:
        raise SwxError("no material on body %s" % b["name"])
    g = lambda k, f=1.0: (lambda v: None if v is None else v * f)(_matprop(m, k))
    return {"name": m.MaterialName, "E": g("EX", 1e-6), "nu": g("NUXY"), "G": g("GXY", 1e-6), "density": g("DENS"),
            "yield": g("SIGYLD", 1e-6), "tensile": g("SIGXT", 1e-6), "alpha": g("ALPX"), "conductivity": g("KX"),
            "specific_heat": g("C")}


def _matprop(m, key):
    try:
        v = m.GetPropertyByName2(0, key, False)
        return v[0] if isinstance(v, tuple) else v
    except pythoncom.com_error:
        return None


def shells(s):
    """[{'name', 'thickness' (mm), 'obj' (ICWShell)}] of a shell study (mesh_type='shell': every
    surface body / sheet-metal body of the part is one shell)."""
    if "shells" not in s._k:
        sm = s._get("ShellManager", "ICWShellManager")
        out = []
        for i in range(sm.ShellCount):
            sh, e = sm.GetShellAt(i, 0)
            sh = cwi(sh, "ICWShell")
            # a sheet-metal body treated as a shell has an empty display name
            out.append({"name": (sh.GetDisplayName() if hasattr(sh, "GetDisplayName") else "") or "Shell-%d" % (i + 1),
                        "obj": sh})
        s._k["shells"] = out
    for d in s._k["shells"]:
        d["thickness"] = d["obj"].ShellThickness
    return s._k["shells"]


def _sheet_metal_solids(s):
    """Solid bodies a pure shell study still lists: the sheet-metal bodies meshed as shells. They
    need the material TOO, or every run fails with error 24 / 'No. of DOF = 0'. In a mixed study
    (MeshType 3) the solids are real solids and are left alone."""
    try:
        return solid_bodies(s) if s.cw.MeshType != 3 else []
    except Exception:
        return []


def shell_define(s, thickness, E=None, nu=None, density=None, yield_strength=None, which=None, thick=False, name="Custom",
                 alpha=None, conductivity=None, specific_heat=None):
    """Thickness (mm) and a custom linear elastic material for the shells of a shell study (all, or
    the indices in which=). thick=False: thin-shell formulation (Kirchhoff; use for span/thickness
    > 20), True: thick (Mindlin). thickness=None keeps the thickness (a sheet-metal body brings its
    own). Results on shells: displacements as usual; stresses from nodal() are those of the
    shell's TOP face (total = membrane + bending) - shell_stress() gives top / bottom / membrane /
    bending; probe with mode='nearest'.
    Sheet-metal part (its body is meshed as a shell): the same material is ALSO put on the solid
    body the study lists - without it every run fails with error 24 ('No. of DOF = 0')."""
    done = shells(s)
    done = done if which is None else [done[i] for i in _lst(which)]
    for d in done:
        sh = d["obj"]
        sh.ShellBeginEdit()
        sh.Formulation = 1 if thick else 0
        sh.ShellUnit = 0
        if thickness is not None:
            sh.ShellThickness = float(thickness)
        m = cwi(sh.GetDefaultMaterial(), "ICWMaterial")
        _fill_material(m, E, nu, density, yield_strength, None, name, alpha, conductivity, specific_heat)
        err = sh.SetShellMaterial(_raw(m))
        e = sh.ShellEndEdit()
        if err or e:
            raise SwxError("shell definition failed: material %s, end edit swsShellEndEditError_e=%s" % (err, e))
        s.yields[d["name"]] = yield_strength
    if _sheet_metal_solids(s):
        material_custom(s, E, nu, density, yield_strength, name=name, alpha=alpha, conductivity=conductivity,
                        specific_heat=specific_heat)
    return [(d["name"], d["obj"].ShellThickness) for d in done]


def shell_material_library(s, name, which=None, thickness=None, thick=None, library=None):
    """Library material by name ('Plain Carbon Steel', 'AISI 304') on the shells of a study (all, or
    the indices in which=); optionally thickness (mm) and formulation (thick=False thin / True
    thick). As in shell_define the material is also put on the solid body of a sheet-metal part.
    Returns shell_props(s)."""
    lib = library or os.path.join(SW_DIR, "lang", "english", "sldmaterials", "solidworks materials.sldmat")
    done = shells(s)
    done = done if which is None else [done[i] for i in _lst(which)]
    for d in done:
        sh = d["obj"]
        sh.ShellBeginEdit()
        if thick is not None:
            sh.Formulation = 1 if thick else 0
        if thickness is not None:
            sh.ShellUnit = 0
            sh.ShellThickness = float(thickness)
        ok = sh.SetLibraryMaterial(lib, name)
        e = sh.ShellEndEdit()
        if not ok or e:
            raise SwxError("shell library material %r failed (set %s, end edit %s) - exact library name needed" % (name, ok, e))
    if _sheet_metal_solids(s):
        material_library(s, name, library=library)
    props = shell_props(s)
    for d, pr in zip(shells(s), props):
        s.yields[d["name"]] = pr.get("yield")
    return props


def shell_props(s):
    """[{'shell', 'thickness' (mm), 'thick' (formulation), 'name', 'E', 'nu', 'G', 'density', 'yield',
    'tensile'}] - the material each shell REALLY uses (ICWShell.GetShellMaterial; GetDefaultMaterial
    is only a blank to fill in and reads back defaults)."""
    out = []
    for d in shells(s):
        sh = d["obj"]
        m = cwi(sh.GetShellMaterial(), "ICWMaterial")
        g = lambda k, f=1.0: None if m is None else (lambda v: None if v is None else v * f)(_matprop(m, k))
        out.append({"shell": d["name"], "thickness": sh.ShellThickness, "thick": bool(sh.Formulation),
                    "name": None if m is None else m.MaterialName, "E": g("EX", 1e-6), "nu": g("NUXY"),
                    "G": g("GXY", 1e-6), "density": g("DENS"), "yield": g("SIGYLD", 1e-6), "tensile": g("SIGXT", 1e-6)})
    return out


# ---------------------------------------------------------------- fixtures
def fix(s, entities, kind="fixed"):
    """Standard fixture on faces / edges / vertices. kind:
    'fixed' (Fixed Geometry: all translations - and rotations on shells/beams),
    'immovable' (translations only; same as fixed on solids),
    'roller' (Roller/Slider: no motion normal to the planar face, free sliding in it),
    'symmetry' (same condition as roller on a solid's planar face),
    'hinge' (Fixed Hinge on cylindrical faces: radial and axial fixed, free rotation about the axis)."""
    r, err = s.lbc.AddRestraint(RESTRAINTS[kind], _ents(entities), None, 0)
    if r is None or err:
        raise SwxError("AddRestraint(%s) failed: swsRestraintError_e=%s (2 = needs planar face, 3 = needs cylindrical face)" % (kind, err))
    return cwi(r, "ICWRestraint")


def restrain(s, entities, ref="Front Plane", d1=None, d2=None, d3=None, kind="reference", rot=None):
    """Advanced fixture / prescribed displacement. Each of d1, d2, d3 is None (free) or a
    displacement in mm (0 = held, non-zero = prescribed). Meaning of the three directions:
      kind='reference' (Use Reference Geometry), ref = a plane name or planar face: the plane's
          direction 1, direction 2 and normal. With ref='Front Plane' (measured) these are the
          global +X, +Y, +Z - keep that default and think in global axes.
      kind='flat' (On Flat Faces; ref ignored): face direction 1, direction 2, normal to the face
          (d3=0 alone is a roller).
      kind='cylindrical' (On Cylindrical Faces; ref ignored): radial (mm, + = outward),
          circumferential, axial (mm).
    rot = (r1, r2, r3): rotations about the same three directions, None = free, 0 = held (value
    in rad) - they exist only on SHELL edges / vertices and beam joints (solid nodes have no
    rotational freedom). Symmetry of a shell cut by the plane whose normal is direction k: hold
    translation k and the rotations about the two OTHER directions.
    (a plate in the X-Z plane cut at X = const: restrain(s, edge, d1=0, rot=(None, 0, 0)))."""
    code = RESTRAINTS[kind]
    refo = _ref(s.doc, ref) if kind == "reference" else None
    r, err = s.lbc.AddRestraint(code, _ents(entities), refo, 0)
    if r is None or err:
        raise SwxError("AddRestraint(%s) failed: swsRestraintError_e=%s" % (kind, err))
    r = cwi(r, "ICWRestraint")
    r.RestraintBeginEdit()
    r.Unit = 0                                                    # mm
    v = [d1, d2, d3]
    r.SetTranslationComponentsValues2(v[0] is not None, v[1] is not None, v[2] is not None,
                                      *(float(x or 0.0) for x in v))
    if rot is not None:
        w = list(rot)
        r.SetRotationComponentsValues2(w[0] is not None, w[1] is not None, w[2] is not None,
                                       *(float(x or 0.0) for x in w))
    e = r.RestraintEndEdit()
    if e:
        raise SwxError("RestraintEndEdit failed: swsRestraintEndEditError_e=%s" % e)
    return r


# ---------------------------------------------------------------- loads
def _face_geom(ent):
    """(area mm^2, centroid mm, mean outward normal) of a face from its tessellation; None for non-faces."""
    try:
        f = cast(ent["obj"] if isinstance(ent, dict) else ent, "IFace2")
        t = f.GetTessTriangles(True)
        if not t:
            return None
    except Exception:
        return None
    A, C, N = 0.0, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    for i in range(0, len(t), 9):
        p, q, r = t[i:i + 3], t[i + 3:i + 6], t[i + 6:i + 9]
        u = [q[k] - p[k] for k in range(3)]
        v = [r[k] - p[k] for k in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        a = 0.5 * math.sqrt(sum(c * c for c in n))
        A += a
        for k in range(3):
            C[k] += a * (p[k] + q[k] + r[k]) / 3.0
            N[k] += 0.5 * n[k]
    if A <= 0:
        return None
    return A * 1e6, tuple(c / A * 1e3 for c in C), tuple(c * 1e6 for c in N)      # N = sum of area vectors, mm^2


def _lst(x):
    return list(x) if isinstance(x, (list, tuple)) else [x]


def _record(s, kind, name, F=(0, 0, 0), M=(0, 0, 0), at=None, **kw):
    """F in N, M in N.m (pure couple); at = point of action of F (mm) or None when unknown."""
    d = {"kind": kind, "name": name, "F": tuple(F), "M": tuple(M), "at": at}
    d.update(kw)
    s.loads.append(d)
    return d


def force(s, entities, vector, per_item=False, ref="Front Plane"):
    """Force on faces / edges / vertices, as components (N) along the directions of ref. With the
    default ref 'Front Plane' the components are the GLOBAL (Fx, Fy, Fz).
    The vector is the TOTAL over all the selected entities (split between faces in proportion to
    their areas, i.e. a uniform traction - the 'Total' choice of the PropertyManager) unless
    per_item=True (each entity gets the whole vector - the 'Per item' choice).
    On a face the force is a uniform traction: it does not have to be normal to the face."""
    ents = _lst(entities)
    refo = _ref(s.doc, ref)
    share = [1.0] * len(ents)
    geo = [_face_geom(e) for e in ents]
    if not per_item and len(ents) > 1:
        if all(g is not None for g in geo):
            tot = sum(g[0] for g in geo)
            share = [g[0] / tot for g in geo]
        else:
            share = [1.0 / len(ents)] * len(ents)
    out = []
    for e, k, g in zip(ents, share, geo):
        v = [float(c) * k for c in vector]
        if not any(v):
            raise SwxError("zero force")
        ucode = sum(bit for bit, c in zip((1, 2, 4), v) if c)
        f, err = s.lbc.AddForce3(0, 0, 2, 0, 0, 0, [0.0], [0.0], False, False, 0, 0, ucode, 0.0,
                                 [abs(c) for c in v] + [0.0, 0.0, 0.0], False, False, [_raw(e)], refo, False, 0)
        if f is None or err:
            raise SwxError("AddForce3 failed: swsForceError_e=%s" % err)
        f = cwi(f, "ICWForce")
        # magnitudes go in Comps; signs through the 'reverse direction' part of SetForceComponentValues
        f.ForceBeginEdit()
        f.Unit = 0
        f.SetForceComponentValues2(bool(v[0]), bool(v[1]), bool(v[2]), v[0], v[1], v[2])
        e2 = f.ForceEndEdit()
        if e2:
            raise SwxError("ForceEndEdit failed: swsForceEndEditError_e=%s" % e2)
        out.append(f)
        _record(s, "force", None, F=v, at=g[1] if g else None, ref=ref if isinstance(ref, str) else "object")
    return out if len(out) > 1 else out[0]


def normal_force(s, faces_, value, per_item=False):
    """Force normal to faces (N). POSITIVE PUSHES INTO the material (compression, like pressure);
    negative pulls. value is the total over the faces (split by area) unless per_item=True."""
    ents = _lst(faces_)
    geo = [_face_geom(e) for e in ents]
    share = [1.0] * len(ents)
    if not per_item and len(ents) > 1:
        tot = sum(g[0] for g in geo)
        share = [g[0] / tot for g in geo]
    out = []
    for e, k, g in zip(ents, share, geo):
        f, err = s.lbc.AddForce3(1, 0, -1, 0, 0, 0, [0.0], [0.0], False, False, 0, 0, 0, float(value) * k,
                                 [1.0] * 6, False, False, [_raw(e)], None, False, 0)
        if f is None or err:
            raise SwxError("AddForce3(normal) failed: swsForceError_e=%s" % err)
        out.append(cwi(f, "ICWForce"))
        if g:
            # uniform normal traction p = value/area: resultant = -p * (sum of outward area vectors)
            p = float(value) * k / g[0]
            _record(s, "normal_force", None, F=tuple(-p * n for n in g[2]), at=g[1])
    return out if len(out) > 1 else out[0]


def pressure(s, faces_, value):
    """Uniform pressure (MPa) normal to faces. POSITIVE PUSHES INTO the material; a 'tensile
    pressure' pulling a face outward is a NEGATIVE value."""
    ents = _lst(faces_)
    p, err = s.lbc.AddPressure(0, _ents(ents), None, 0)
    if p is None or err:
        raise SwxError("AddPressure failed: swsPressureError_e=%s" % err)
    p = cwi(p, "ICWPressure")
    p.PressureBeginEdit()
    p.Unit = 0                                   # SI (Pa). Unit 3 (N/mm^2) is silently ignored here.
    p.Value = float(value) * 1e6                 # the SIGN reverses it; ReverseDirection2 has no effect on the solution
    e = p.PressureEndEdit()
    if e:
        raise SwxError("PressureEndEdit failed: swsPressureEndEditError_e=%s" % e)
    for ent in ents:
        g = _face_geom(ent)
        if g:
            _record(s, "pressure", None, F=tuple(-float(value) * n for n in g[2]), at=g[1])
    return p


def torque(s, faces_, value, axis, per_item=False):
    """Torque (N.m) on faces about an axis: axis = name of a reference axis ('Axis1') or a
    cylindrical face (object/dict) whose axis is used. value is the total over the faces (split by
    area) unless per_item=True. The sense follows the axis direction, which is not obvious for a
    cylindrical face: stresses and |twist| do not depend on it; if the sense matters, read it
    from twist() after the run and negate the value if needed."""
    ents = _lst(faces_)
    refo = _ref(s.doc, axis)
    geo = [_face_geom(e) for e in ents]
    share = [1.0] * len(ents)
    if not per_item and len(ents) > 1:
        tot = sum(g[0] for g in geo)
        share = [g[0] / tot for g in geo]
    out = []
    for e, k in zip(ents, share):
        f, err = s.lbc.AddForce3(2, 0, -1, 0, 0, 0, [0.0], [0.0], False, False, 0, 0, 0, float(value) * k,
                                 [1.0] * 6, False, False, [_raw(e)], refo, False, 0)
        if f is None or err:
            raise SwxError("AddForce3(torque) failed: swsForceError_e=%s (4 = reference must be an axis or cylindrical face)" % err)
        out.append(cwi(f, "ICWForce"))
        _record(s, "torque", None, T=float(value) * k)
    return out if len(out) > 1 else out[0]


def gravity(s, vector=(0, -9.81, 0), ref="Front Plane"):
    """Gravity as acceleration components (m/s^2) along the directions of ref (default plane
    'Front Plane' -> global X, Y, Z). Needs a density in the material."""
    g, err = s.lbc.AddGravity(_ref(s.doc, ref), 0)
    if g is None or err:
        raise SwxError("AddGravity failed: swsGravityError_e=%s" % err)
    g = cwi(g, "ICWGravity")
    g.GravityBeginEdit()
    g.Unit = 0
    g.SetGravitationalAcclerationValues(float(vector[0]), float(vector[1]), float(vector[2]))
    e = g.GravityEndEdit()
    if e:
        raise SwxError("GravityEndEdit failed: %s" % e)
    _record(s, "gravity", None, g=tuple(vector))
    return g


def remote_load(s, faces_, at, force_=(0, 0, 0), moment=(0, 0, 0), rigid=False):
    """Remote load: force (N) and moment (N.m), global components, acting at the point `at` (mm,
    global) and transferred to the faces - connection 'Distributed' (default; the faces stay
    deformable) or 'Rigid' (rigid=True: the faces move as a rigid body)."""
    ents = _lst(faces_)
    r, err = s.lbc.AddRemoteLoad(0, _ents(ents), 0, float(at[0]), float(at[1]), float(at[2]), 0)
    if r is None or err:
        raise SwxError("AddRemoteLoad failed: swsLoadsAndRestraintsError_e=%s" % err)
    r = cwi(r, "ICWRemoteLoad")
    r.RemoteLoadBeginEdit()
    r.ConnectionType = 0 if rigid else 1
    r.ForceUnit = 0
    r.MomentUnit = 0
    # static studies take the ...Ex2 setters: per direction a code (0 none, 1 force/moment, 2 translation/rotation)
    f, m = [float(c) for c in force_], [float(c) for c in moment]
    r.SetForceOrTranslationValuesEx2(any(f), 1 if f[0] else 0, f[0], 1 if f[1] else 0, f[1], 1 if f[2] else 0, f[2])
    r.SetMomentOrRotationValuesEx2(any(m), 1 if m[0] else 0, m[0], 1 if m[1] else 0, m[1], 1 if m[2] else 0, m[2])
    e = r.RemoteLoadEndEdit()
    if e:
        raise SwxError("RemoteLoadEndEdit failed: swsRemoteLoadEndEditError_e=%s" % e)
    _record(s, "remote", None, F=f, M=m, at=tuple(at))
    return r


def load_count(s):
    return s.lbc.Count


# ---------------------------------------------------------------- connections
def global_contact(s, kind="bonded", compatible_mesh=False):
    """Global interaction between touching bodies / components: 'bonded' (what a new study has),
    'contact' (no penetration) or 'free'. Component contacts and contact sets override it."""
    # swsContactType_e numbering (0 bonded, 1 free, 2 no penetration) - NOT swsContactSetTypeStaticNonLinear_e
    # as the help page says: measured, 1 disconnects the bodies (unstable -> run error 24), 3 is ignored.
    code = {"bonded": 0, "free": 1, "contact": 2}[kind]
    cm = s.contacts
    cm.SetGlobalContact(code, 0 if compatible_mesh else 1)
    # In an ASSEMBLY study SetGlobalContact changes nothing in the solution, and editing the type of
    # the 'Global Interaction' component contact is ignored too (both measured). What works:
    # delete it and make a component interaction over all top-level components.
    if s.doc.GetType() == K.swDocASSEMBLY:
        for i in range(cm.ContactComponentCount):
            c = cwi(cm.GetContactComponentAt(i), "ICWContactComponent")
            if c.ContactName.lower().startswith("global"):
                cm.DeleteContactComponent(c.ContactName)
                break
        component_contact(s, components(s.doc), kind, compatible_mesh)


def contacts(s):
    """[{'name', 'kind' ('bonded' | 'free' | 'contact'), 'suppressed'}] of the component interactions
    of the study (the first one is the global interaction)."""
    cm = s.contacts
    inv = {0: "bonded", 1: "free", 2: "contact"}
    out = []
    for i in range(cm.ContactComponentCount):
        c = cwi(cm.GetContactComponentAt(i), "ICWContactComponent")
        out.append({"name": c.ContactName, "kind": inv.get(c.ContactComponentType, c.ContactComponentType),
                    "suppressed": bool(c.State)})
    return out


def component_contact(s, components_, kind="bonded", compatible_mesh=False):
    """Component interaction between some components of an assembly (IComponent2 objects):
    'bonded', 'contact' (no penetration), 'free'. Overrides the global interaction for them."""
    code = {"bonded": 0, "free": 1, "contact": 2}[kind]            # swsContactType_e
    ents = _ents(_lst(components_))
    c, err = s.contacts.CreateContactComponent(code, 0 if compatible_mesh else 1, ents[0], 0)
    if c is None or err:
        raise SwxError("CreateContactComponent failed: swsContactComponentEndEditError_e=%s" % err)
    c = cwi(c, "ICWContactComponent")
    if len(ents) > 1:
        c.ContactComponentBeginEdit()
        for e in ents[1:]:
            c.InsertEntity(e)
        e2 = c.ContactComponentEndEdit()
        if e2:
            raise SwxError("ContactComponentEndEdit failed: %s" % e2)
    return c


def contact_set(s, set1, set2, kind="bonded"):
    """Local interaction (contact set) between chosen entities: set1 = faces, edges (shell edges)
    or vertices of one body, set2 = FACES of the other. kind 'bonded' | 'contact' (no penetration)
    | 'free'. A bonded set also bonds entities that do NOT touch (measured: shell edges 1 mm above
    a solid's face) - the way to connect shells / surfaces across a modelling gap, which the
    global interaction does not do (its clearance is 0.01 % of the model size, see
    global_clearance). Overrides the global and component interactions for these entities."""
    code = {"bonded": 1, "contact": 0, "free": 3}[kind]              # swsContactSetTypeStaticNonLinear_e
    c, err = s.contacts.CreateContactSet2(code, 0, _ents(_lst(set1)), _ents(_lst(set2)), 0)
    if c is None or err:
        raise SwxError("CreateContactSet2 failed: swsContactSetError_e=%s (set2 must be faces)" % err)
    return cwi(c, "ICWContactSet")


def global_clearance(s, gap=None, shell_edges=True):
    """Read / set the gap range of the GLOBAL bonded interaction: entities closer than `gap` mm are
    bonded although they do not touch. A new study has 'include clearance' with 0.01 % of the
    model size, so real modelling gaps (a tube drawn 1 mm above a plate) are NOT bonded and the
    part behind the gap carries nothing. gap=None only reads. Returns {'include', 'gap' (the value
    stored, mm)}. A contact_set(...) between the entities is the explicit alternative; both gave
    identical reactions in testing."""
    cm = s.contacts
    g = None
    for i in range(cm.ContactComponentCount):
        c = cwi(cm.GetContactComponentAt(i), "ICWContactComponent")
        if g is None or c.ContactName.lower().startswith("global"):
            g = c
            if c.ContactName.lower().startswith("global"):
                break
    if g is None:
        raise SwxError("the study has no global interaction")
    if gap is not None:
        g.ContactComponentBeginEdit()
        g.IncludeClearance2 = True
        g.ClearanceUnit = 0                                      # mm
        g.ClearanceValue = float(gap)
        if shell_edges:
            try:
                g.IncludeShellEdgeSolidOrShellFace2 = True
            except Exception:
                pass
        e = g.ContactComponentEndEdit()
        if e:
            raise SwxError("ContactComponentEndEdit failed: %s" % e)
        s._c.clear()
    return {"include": bool(g.IncludeClearance2), "gap": g.ClearanceValue}


# ---------------------------------------------------------------- mesh
def mesh_control(s, entities, size, ratio=1.5):
    """Local element size (mm) on faces / edges / vertices / components; ratio = growth ratio of
    the element size away from them. Add controls BEFORE mesh()."""
    mc, err = s.cwmesh.ApplyMeshControl(_ents(entities), 0)
    if mc is None or err:
        raise SwxError("ApplyMeshControl failed: swsMeshControlError_e=%s" % err)
    mc = cwi(mc, "ICWMeshControl")
    mc.MeshControlBeginEdit()
    mc.Units = 0
    mc.ElementSize = float(size)
    mc.Ratio = float(ratio)
    e = mc.MeshControlEndEdit()
    if e:
        raise SwxError("MeshControlEndEdit failed: %s" % e)
    s._c.clear()
    return mc


def mesh_defaults(s, mesher="standard"):
    """The mesh parameters SOLIDWORKS proposes for this model - what the Mesh PropertyManager
    shows when it is opened and what "default mesh" in a task description means - per mesher:
      'standard'  -> (global element size mm, tolerance mm)            [tolerance = 5 % of the size]
      'curvature' -> (maximum element size mm, minimum element size mm) [measured: max = 2 x the
                     standard size, min = max / 5 on parts with curved faces; max = min = the
                     standard size on a plain block]
      'blended'   -> (maximum, minimum) of the blended curvature-based mesher [max = 2 x the
                     standard size; the minimum depends on the geometry: 5 % ... 100 % of max]"""
    m = s.cwmesh
    if mesher == "standard":
        r = m.GetDefaultElementSizeAndTolerance(0, 0.0, 0.0)
        return r[-2], r[-1]
    if mesher == "curvature":
        r = m.GetDefaultMaxAndMinElementSize(0, 0.0, 0.0)
        return r[-2], r[-1]
    if mesher == "blended":
        keep = m.MesherType
        m.SetMeshAndParamsForDefaultBCB()                         # sets the mesher too: put it back
        r = m.MaxElementSize * 1e3, m.MinElementSize * 1e3
        m.MesherType = keep
        return r
    raise SwxError("mesher must be one of %s" % sorted(MESHERS))


def mesh(s, size=None, tolerance=None, quality="high", mesher="curvature", min_size=None, growth=None,
         min_elements_per_circle=None):
    """Mesh the study. mesher 'standard' | 'curvature' | 'blended' (what a new study starts with).
    size=None: that MESHER's own default (mesh_defaults(s, mesher)) - the mesh the PropertyManager
    gives when nothing is changed. Otherwise size = global element size in mm (standard) or the
    MAXIMUM element size (curvature meshers), with
      standard : tolerance (default 5 % of size);
      curvature / blended : min_size = MINIMUM element size (default 5 % of size; the mesher's own
          default minimum when size is None too). ICWStudy.CreateMesh takes it as its THIRD
          argument - the ICWMesh.MinElementSize property is overwritten by that call (which is why
          setting the property alone changed nothing).
    quality 'high' (second-order elements, 10-node tetrahedra; use this) or 'draft' (linear: far
    too stiff in bending). growth, min_elements_per_circle: curvature meshers only.
    Returns mesh_info(s) plus 'used': {'mesher', 'default' (True when the mesher's defaults were
    used), 'size' + 'tolerance' (standard) or 'max_size' + 'min_size' (curvature meshers)}."""
    m = s.cwmesh
    m.Quality = 1 if quality == "high" else 0
    m.MesherType = MESHERS[mesher]
    if mesher == "standard":
        dsize, dtol = mesh_defaults(s)
        a = float(size) if size else dsize
        b = float(tolerance) if tolerance else (dtol if not size else a * 0.05)
        used = {"mesher": mesher, "default": not size and not tolerance, "size": a, "tolerance": b}
    else:
        dmax, dmin = mesh_defaults(s, mesher)
        m.MesherType = MESHERS[mesher]
        a = float(size) if size else dmax
        b = float(min_size) if min_size else float(tolerance) if tolerance else (dmin if not size else a * 0.05)
        b = min(a, b)
        used = {"mesher": mesher, "default": not size and not min_size and not tolerance, "max_size": a, "min_size": b}
        if growth:
            m.GrowthRatio = float(growth)
        if min_elements_per_circle:
            m.MinElementsInCircle = int(min_elements_per_circle)
    t = time.time()
    err = s.cw.CreateMesh(0, a, b)
    s.mesh_seconds = time.time() - t
    s._c.clear()
    if err:
        raise SwxError("CreateMesh failed: swsStudyMeshError_e=%s (%s)" % (err, MESH_ERRORS.get(err, "?")))
    info = mesh_info(s)
    if info["state"] != 1 or not info["nodes"]:
        raise SwxError("mesh not created: %s" % info)
    info["used"] = used
    return info


def mesh_info(s):
    """{'nodes', 'elements', 'size', 'min_size', 'tolerance' (mm), 'quality', 'mesher', 'state'
    (1 = exists and current, 2 = out of date, 3 = failed, 0 = none), 'max_aspect', 'seconds'}."""
    m = s.cwmesh
    inv = {v: k for k, v in MESHERS.items()}
    d = {"nodes": m.NodeCount, "elements": m.ElementCount, "quality": "high" if m.Quality == 1 else "draft",
         "mesher": inv.get(m.MesherType, m.MesherType), "state": m.MeshState, "seconds": s.mesh_seconds,
         "controls": m.MeshControlCount}
    for k, a in (("size", "ElementSize"), ("tolerance", "Tolerance"), ("min_size", "MinElementSize"),
                 ("max_size", "MaxElementSize"), ("max_aspect", "MaxAspectRatio")):
        try:
            v = getattr(m, a)
            d[k] = v * 1e3 if k != "max_aspect" else v
        except Exception:
            d[k] = None
    return d


# ---------------------------------------------------------------- run
def _read_text(path):
    raw = open(path, "rb").read()
    return raw.decode("utf-16", "replace") if raw.count(b"\x00") > len(raw) // 4 else raw.decode("latin-1")


def _solver_log(s, lines=12):
    """Last lines of the solver's .OUT / .LOG file of the study (why a run failed)."""
    d = s.results_dir
    out = ""
    if d and os.path.isdir(d):
        for ext in (".OUT", ".LOG"):
            for f in os.listdir(d):
                if f.lower().endswith(("-" + s.name + ext).lower()):
                    try:
                        t = [l.strip() for l in _read_text(os.path.join(d, f)).splitlines() if l.strip()]
                        out += "\n  %s: ...%s" % (f, " | ".join(t[-lines:]))
                    except OSError:
                        pass
    return out


def _solved_since(s, t0):
    """True when the results database of the study was written after t0 and the solver log shows
    a non-empty system."""
    d = s.results_dir
    if not (d and os.path.isdir(d)):
        return False
    fresh = dof = False
    for f in os.listdir(d):
        fl = f.lower()
        if fl.endswith(("-" + s.name + ".cwr").lower()) and os.path.getmtime(os.path.join(d, f)) >= t0 - 1.0:
            fresh = True
        if fl.endswith(("-" + s.name + ".log").lower()):
            m = re.search(r"No\. of DOF\s*=\s*(\d+)", _read_text(os.path.join(d, f)))
            dof = bool(m and int(m.group(1)) > 0)
    return fresh and dof


def run(s, attempts=3, check=True, tol=0.05):
    """Solve. Raises SwxError with the reason on failure. Returns {'seconds', 'nodes', 'elements',
    'equilibrium'} (+ 'warning' when RunAnalysis reported error 24 although the solver finished -
    see below - or when the equilibrium check is off by more than 1 %).
    'equilibrium': {'ok', 'force_error', 'moment_error'} from equilibrium(s) - whole-model
    reaction against the loads applied through these helpers - or None when it cannot be computed
    (no loads recorded: an existing study, prescribed displacements only). With check=True a force
    error above `tol` RAISES: the results are garbage. Seen with the BLENDED mesher on sheet-metal
    shells at a small maximum size: the solver finished without any error and returned
    displacements 30 % off and reactions that did not sum to the load, in most runs. Re-mesh with
    mesher='standard' (or another size) - never report numbers of such a run. check=False only
    flags ('ok': False).
    RunAnalysis now and then returns 24 ('analysis failed') on a sound multibody/assembly study:
    sometimes the solution was written anyway, sometimes the solver did not start (log: 'No. of DOF
    = 0'). So after a 24 the results database is checked (written during this call, DOF > 0) and
    otherwise the run is repeated, up to `attempts` times. A model that is really unstable usually
    does NOT raise: it returns absurd displacements - check_sane() catches that."""
    t = time.time()
    warning = None
    for k in range(max(1, attempts)):
        t0 = time.time()
        err = s.cw.RunAnalysis()
        if err != 24:
            break
        if s.results_dir and _solved_since(s, t0):
            warning = "RunAnalysis returned 24 on attempt %d but the solver finished and wrote results" % (k + 1)
            err = 0
            break
    s.solve_seconds = time.time() - t
    s._c.clear()
    if err:
        raise SwxError("RunAnalysis failed: swsRunAnalysisError_e=%s (%s)%s" % (
            err, RUN_ERRORS.get(err, "see swdoc --enum swsRunAnalysisError_e"), _solver_log(s)))
    if s._k.get("Results", 1) is None:
        del s._k["Results"]                      # a None fetched before the solve must not stay cached
    if s.results is None:
        del s._k["Results"]
        raise SwxError("RunAnalysis returned 0 but the study has no results object - seen when the SOLIDWORKS "
                       "process had grown to about 3.6 GB (sw_process()): save, restart_sw(), sim_load(), re-open and re-run")
    m = s.cwmesh
    out = {"seconds": round(s.solve_seconds, 2), "nodes": m.NodeCount, "elements": m.ElementCount}
    if k:
        out["attempts"] = k + 1
    if warning:
        out["warning"] = warning
    out["equilibrium"] = None
    s.step = 1
    if s.kind != "static":
        # frequency / buckling: displacements are normalised mode shapes; thermal: no displacements
        try:
            out["steps"] = steps(s)
        except Exception:
            pass
        return out
    if s.cw.MeshType == 4:
        out["equilibrium_note"] = "beam mesh: not checked - compare beam_forces() at the supports with hand statics"
        return out
    check_sane(s)
    if any(l["kind"] == "gravity" for l in s.loads) and _has_beams(s):
        out["equilibrium_note"] = "not checked: gravity with beams (their weight is not known here) - compare reactions(s) with rho A L g"
    elif s.loads and not s.loads_known:
        out["equilibrium_note"] = "not checked: a load whose resultant is not tracked here (set_load_value edit, centrifugal, bearing, non-uniform pressure) - compare reactions(s) with your hand value"
    elif s.loads:
        try:
            e = equilibrium(s)
        except Exception as ex:
            e = None
            out["equilibrium_note"] = "not computed: %r" % (ex,)
        if e is not None:
            out["equilibrium"] = {"ok": e["ok"], "force_error": e["force_error"], "moment_error": e["moment_error"]}
            if e["force_error"] > tol:
                msg = ("results are NOT in equilibrium: whole-model reaction %s N against applied %s N (error %.3g) - "
                       "garbage solution (seen with the blended mesher on shells: re-mesh with mesher='standard'), "
                       "or a load the fixture swallowed / applied per item" % (
                           tuple(round(x, 4) for x in e["reaction_F"]), tuple(round(x, 4) for x in e["applied_F"]),
                           e["force_error"]))
                if check:
                    raise SwxError(msg)
                out["warning"] = msg
            elif not e["ok"]:
                out["warning"] = "equilibrium off: force error %.3g, moment error %s" % (e["force_error"], e["moment_error"])
    return out


def check_sane(s, factor=0.5):
    """Raise when the largest displacement exceeds factor x the model size: the signature of a
    model that can move as a rigid body (missing restraint, parts not bonded) or of a wrong unit."""
    np = _np()
    _, xyz = nodes(s)
    size = float(np.linalg.norm(xyz.max(axis=0) - xyz.min(axis=0)))
    u = float(np.abs(nodal(s, "URES")).max())
    if not (u <= factor * size):
        raise SwxError("largest displacement %.4g mm on a model of %.4g mm: under-restrained model "
                       "(rigid-body motion), unbonded parts, or wrong units" % (u, size))
    return u


# ---------------------------------------------------------------- result arrays
def _np():
    import numpy
    return numpy


def nodes(s):
    """(ids, xyz): node numbers (int array) and coordinates in mm (n x 3 float array)."""
    if "nodes" not in s._c:
        np = _np()
        a = np.array(s.cwmesh.GetNodes(), dtype=float).reshape(-1, 4)
        s._c["nodes"] = (a[:, 0].astype(int), a[:, 1:] * 1e3)
    return s._c["nodes"]


def elements(s):
    """(conn, centres): conn = n x 10 array of node numbers per element (columns 4-9 are -1 for a
    draft mesh), centres in mm."""
    if "elems" not in s._c:
        np = _np()
        a = np.array(s.cwmesh.GetElements(), dtype=float).reshape(-1, 16)
        s._c["elems"] = (a[:, 1:11].astype(int), a[:, 11:14] * 1e3)
    return s._c["elems"]


def _kind(comp):
    c = comp.upper()
    if c in THERMAL:
        return c, "thermal"
    if c in DISP:
        return c, "disp"
    if c in STRESS:
        return c, "stress"
    if c in STRAIN:
        return c, "strain"
    raise SwxError("unknown result component %r; use %s" % (comp, sorted(list(DISP) + list(STRESS) + list(STRAIN) + list(THERMAL))))


def _table(s, kind, ref=None, step=None):
    step = int(step or s.step)
    refo = _ref(s.doc, ref) if ref is not None else None
    key = ("tab", kind, step, ref if isinstance(ref, str) or ref is None else id(ref))
    if key not in s._c:
        np = _np()
        r = s.results
        if kind == "disp":
            a, err = r.GetTranslationalDisplacement(step, refo, 0, 0)
            w = 5
        elif kind == "rot":
            a, err = r.GetRotationalDisplacement(step, refo, 0, 0)          # radians
            w = 5
        elif kind == "stress":
            a, err = r.GetStress(0, step, refo, 3, 0)
            w = 12
        elif kind == "thermal":
            # unit 0 = SI (K, K/m, W/m^2). Asking for Celsius (2) returns the fluxes in cal/(s.cm^2)
            # - the argument is read as a unit SYSTEM (measured) - so SI is asked and TEMP converted.
            a, err = r.GetThermalValues(step, refo, 0, 0)
            w = 10
        else:
            a, err = r.GetStrain(0, step, refo, 0)
            w = 13
        if err or a is None:
            raise SwxError("no %s results at step %s: swsResultsError_e=%s (1 = no results database: run the study; "
                           "2 = no such step / mode; 3 = bad reference geometry)" % (kind, step, err))
        a = np.array(a, dtype=float).reshape(-1, w)
        if kind == "thermal":
            a[:, 1] -= 273.15                                     # deg C
        ids, _ = nodes(s)
        if len(a) != len(ids) or (a[:, 0].astype(int) != ids).any():
            raise SwxError("result table does not match the mesh nodes")
        s._c[key] = a
    return s._c[key]


def nodal(s, comp, ref=None, step=None):
    """Value of a component at every node (array aligned with nodes(s)). Components:
    UX UY UZ URES (mm) | SX SY SZ TXY TXZ TYZ P1 P2 P3 VON INT (MPa, node-averaged) |
    EPSX EPSY EPSZ GMXY GMXZ GMYZ ESTRN E1 E2 E3 (-), SEDENS, ENERGY |
    RX RY RZ RRES (rotations in rad: shells and beams) |
    thermal studies: TEMP (deg C), GRADX GRADY GRADZ GRADN (K/m), HFLUXX HFLUXY
    HFLUXZ HFLUXN (W/m^2).
    ref=None: global axes. ref = name of a plane / AXIS / coordinate system (or the object): the
    components are taken in that reference - with an axis X = radial, Y = circumferential (hoop),
    Z = axial (the 'Advanced options > reference geometry' of a plot definition).
    step: mode number (frequency / buckling mode shapes) or time step (transient); default s.step
    (1; change it for all readers with set_step)."""
    c = comp.upper()
    if c in _ROT_COL:
        return _table(s, "rot", ref, step)[:, _ROT_COL[c]]
    c, kind = _kind(comp)
    col = {"disp": _DISP_COL, "stress": _STRESS_COL, "strain": _STRAIN_COL, "thermal": _THERMAL_COL}[kind][c]
    return _table(s, kind, ref, step)[:, col]


_ROT_COL = {"RX": 1, "RY": 2, "RZ": 3, "RRES": 4}


def set_step(s, step):
    """Make every result reader (nodal, probe, values_on, result_minmax ...) use this result step:
    the MODE number of a frequency / buckling study (mode shapes), the TIME STEP of a transient
    thermal study. run() resets it to 1. steps(s) gives the number available."""
    s.step = int(step)
    return s.step


def steps(s):
    """Number of result steps: modes of a frequency / buckling study, time steps of a transient
    thermal study, 1 for static / steady state."""
    return int(s.results.GetMaximumAvailableSteps())


def result_minmax(s, comp, ref=None, step=None):
    """{'min', 'min_at', 'min_node', 'max', 'max_at', 'max_node'} of a component over the whole
    model (algebraic min/max; locations in mm). ref, step as in nodal()."""
    v = nodal(s, comp, ref, step)
    ids, xyz = nodes(s)
    i, j = int(v.argmin()), int(v.argmax())
    return {"min": float(v[i]), "min_at": tuple(xyz[i]), "min_node": int(ids[i]),
            "max": float(v[j]), "max_at": tuple(xyz[j]), "max_node": int(ids[j])}


def api_minmax(s, comp):
    """The same min/max as SOLIDWORKS reports it (ICWResults.GetMinMax*): (min_node, min, max_node, max).
    A cross-check of the array layout used by nodal()."""
    c, kind = _kind(comp)
    r = s.results
    if kind == "disp":
        a, err = r.GetMinMaxDisplacement(DISP[c], 1, None, 0, 0)
    elif kind == "stress":
        a, err = r.GetMinMaxStress(STRESS[c], 0, 1, None, 3, 0)
    else:
        a, err = r.GetMinMaxStrain(STRAIN[c], 0, 1, None, 0)
    if err:
        raise SwxError("GetMinMax failed: swsResultsError_e=%s" % err)
    return int(a[0]), a[1], int(a[2]), a[3]


def values_on(s, comp, entity, ref=None, step=None):
    """Values of a component at the mesh nodes lying on a face / edge / vertex:
    [(node, (x, y, z) mm, value)]. min()/max()/mean over a face or along an edge come from this.
    ref, step as in nodal()."""
    nd = _entity_nodes(s, entity)
    v = nodal(s, comp, ref, step)
    idx = _index(s)
    _, xyz = nodes(s)
    return [(int(n), tuple(xyz[idx[n]]), float(v[idx[n]])) for n in nd]


def _index(s):
    if "index" not in s._c:
        ids, _ = nodes(s)
        s._c["index"] = {int(n): i for i, n in enumerate(ids)}
    return s._c["index"]


def _entity_nodes(s, entity):
    out = []
    for ent in _lst(entity):
        e = _raw(ent)
        r = s.cwmesh.GetNodeDataFromEntity(e, 0)
        a = r[0] if isinstance(r, tuple) and isinstance(r[0], (tuple, list)) else r
        a = [x for x in (a or ()) if x is not None]
        if len(a) < 4:
            # GetNodeDataFromEntity returns nothing for some entities although they carry nodes
            # (measured: the closed circular edge of a surface body): find the nodes by geometry
            got = _nodes_on_edge(s, ent)
            if not got:
                raise SwxError("no mesh nodes on that entity (mesh the study first; entity objects go stale after a rebuild)")
            out += got
            continue
        out += [int(a[i]) for i in range(0, len(a), 4)]
    return sorted(set(out))


def _nodes_on_edge(s, ent, tol=1e-3):
    """Node numbers lying on a straight or circular edge, by distance (mm); [] for anything else."""
    from swx import _edge_desc
    np = _np()
    try:
        d = ent if isinstance(ent, dict) and "p1" in ent else _edge_desc(cast(ent["obj"] if isinstance(ent, dict) else ent, "IEdge"))
    except Exception:
        return []
    ids, xyz = nodes(s)
    if d.get("type") == "line":
        p1, p2 = np.array(d["p1"]), np.array(d["p2"])
        u = p2 - p1
        L = float(np.linalg.norm(u))
        if L <= 0:
            return []
        u /= L
        w = xyz - p1
        t = w @ u
        dist = np.linalg.norm(w - np.outer(t, u), axis=1)
        ok = (dist < tol) & (t > -tol) & (t < L + tol)
    elif d.get("type") == "circle" and near(d["p1"], d["p2"], 1e-6):          # full circle
        c, ax = np.array(d["center"]), np.array(d["axis"], dtype=float)
        w = xyz - c
        h = w @ ax
        rad = np.linalg.norm(w - np.outer(h, ax), axis=1)
        ok = (np.abs(h) < tol) & (np.abs(rad - d["radius"]) < tol)
    else:
        return []
    return [int(n) for n in ids[ok]]


def twist(s, entity, origin=(0, 0, 0), axis=(0, 0, 1)):
    """Rotation of the nodes on a face / edge about an axis (point `origin` mm, direction `axis`):
    {'angle_rad' (mean of tangential displacement / radius, right-hand positive about `axis`),
    'angle_deg', 'ut_mean', 'ut_min', 'ut_max' (tangential displacement, mm), 'radius_mean', 'nodes'}.
    Use it for angles of twist: the AVERAGE around a circular edge cancels the small bending that
    a torque load adds on a free mesh (a single probed point does not - measured 2 % scatter)."""
    np = _np()
    idx = _index(s)
    _, xyz = nodes(s)
    rows = [idx[n] for n in _entity_nodes(s, entity)]
    a = np.array(axis, dtype=float)
    a /= np.linalg.norm(a)
    U = np.column_stack([nodal(s, c)[rows] for c in ("UX", "UY", "UZ")])
    d = xyz[rows] - np.array(origin, dtype=float)
    rv = d - np.outer(d @ a, a)
    r = np.linalg.norm(rv, axis=1)
    ok = r > 1e-9
    t = np.cross(a, rv[ok] / r[ok][:, None])
    ut = (U[ok] * t).sum(axis=1)
    ang = float((ut / r[ok]).mean())
    return {"angle_rad": ang, "angle_deg": math.degrees(ang), "ut_mean": float(ut.mean()), "ut_min": float(ut.min()),
            "ut_max": float(ut.max()), "radius_mean": float(r[ok].mean()), "nodes": int(ok.sum())}


# ---------------------------------------------------------------- probe
_EDGES = ((0, 1), (1, 2), (0, 2), (0, 3), (1, 3), (2, 3))


def _shape(L, pairs):
    """Shape functions of a 10-node tetrahedron at barycentric L (4 values); pairs[k] = the corner
    pair of mid-side node 4+k."""
    N = [L[i] * (2 * L[i] - 1) for i in range(4)]
    N += [4 * L[a] * L[b] for a, b in pairs]
    return N


def _locate(s, pt, k=40):
    """Element containing the point (mm) and its natural coordinates: (element index, node indices,
    N weights). Quadratic elements are inverted with Newton iterations (curved sides included)."""
    np = _np()
    if s.cw.MeshType != 0:
        raise SwxError("interpolated probing is for solid meshes; use probe(..., mode='nearest') on shells and beams")
    conn, cen = elements(s)
    ids, xyz = nodes(s)
    idx = _index(s)
    p = np.array(pt, dtype=float)
    d = ((cen - p) ** 2).sum(axis=1)
    order = np.argpartition(d, k)[:k] if len(d) > k else np.arange(len(d))
    order = order[np.argsort(d[order])]
    best = None
    for ei in order:
        cn = conn[ei]
        quad = cn[4] > 0
        ni = [idx[int(n)] for n in (cn if quad else cn[:4])]
        X = xyz[ni]
        T = np.column_stack((X[1] - X[0], X[2] - X[0], X[3] - X[0]))
        try:
            l = np.linalg.solve(T, p - X[0])
        except np.linalg.LinAlgError:
            continue
        L = np.array([1 - l.sum(), l[0], l[1], l[2]])
        pairs = None
        if quad:
            pairs = []
            for m in range(4, 10):
                dm = [((X[m] - 0.5 * (X[a] + X[b])) ** 2).sum() for a, b in _EDGES]
                pairs.append(_EDGES[int(np.argmin(dm))])
            for _ in range(12):                                   # Newton on x(L) = p
                N = np.array(_shape(L, pairs))
                r = p - N @ X
                if (r ** 2).sum() < 1e-18:
                    break
                # dN/dl_j, with L0 = 1 - l1 - l2 - l3
                dN = np.zeros((10, 3))
                dL = np.array([[-1, -1, -1], [1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=float)
                for i in range(4):
                    dN[i] = (4 * L[i] - 1) * dL[i]
                for m, (a, b) in enumerate(pairs):
                    dN[4 + m] = 4 * (L[a] * dL[b] + L[b] * dL[a])
                J = X.T @ dN
                try:
                    dl = np.linalg.solve(J, r)
                except np.linalg.LinAlgError:
                    break
                l = L[1:] + dl
                L = np.array([1 - l.sum(), l[0], l[1], l[2]])
        inside = float(L.min())
        if best is None or inside > best[0]:
            N = _shape(L, pairs) if quad else list(L)
            best = (inside, int(ei), ni, np.array(N))
        if inside > -1e-6:
            break
    if best is None:
        raise SwxError("could not locate an element near %s" % (pt,))
    return best


def probe(s, comp, point, mode="interp", on=None, tol=None, ref=None, step=None):
    """Value of a result component at a point (x, y, z) in mm, global coordinates.
      mode='interp' (default): interpolated INSIDE the element that contains the point with the
          element's own shape functions - the value at exactly that location.
      mode='nearest': value at the nearest mesh node (what clicking with the SOLIDWORKS Probe tool
          gives); with on=<face/edge> the nearest node ON that entity.
    Returns a dict: value, mode, node / distance (nearest) or element / inside (interp; 'inside' is
    the smallest natural coordinate, >= 0 inside the element, slightly negative = point just
    outside the mesh, e.g. on the true curved surface between chord nodes), at.
    A point farther than tol (default: one global element size) from the mesh raises.
    The first reading fetches the whole result table: 10 s at 50 000 nodes, over 5 min at 260 000; then it is immediate."""
    np = _np()
    v = nodal(s, comp, ref, step)
    ids, xyz = nodes(s)
    p = np.array(point, dtype=float)
    if tol is None:
        tol = (s.cwmesh.ElementSize or 0.0) * 1e3 or 1e9
    if mode == "nearest" or on is not None:
        if on is not None:
            idx = _index(s)
            cand = np.array([idx[n] for n in _entity_nodes(s, on)])
        else:
            cand = np.arange(len(ids))
        d = ((xyz[cand] - p) ** 2).sum(axis=1)
        j = int(cand[int(d.argmin())])
        dist = float(math.sqrt(d.min()))
        if dist > tol:
            raise SwxError("nearest node is %.3g mm from %s - wrong coordinates/axes?" % (dist, tuple(point)))
        return {"value": float(v[j]), "mode": "nearest", "node": int(ids[j]), "at": tuple(xyz[j]), "distance": dist}
    inside, ei, ni, N = _locate(s, point)
    if inside < -0.25:
        raise SwxError("point %s is outside the mesh (natural coordinate %.3g) - wrong coordinates/axes?" % (tuple(point), inside))
    return {"value": float(N @ v[ni]), "mode": "interp", "element": ei + 1, "inside": inside, "at": tuple(point)}


def probe_many(s, comps, point, **kw):
    """{component: value} at one point for several components."""
    return {c: probe(s, c, point, **kw)["value"] for c in comps}


# ---------------------------------------------------------------- reactions, equilibrium
def reactions(s, entities=None):
    """Reaction force on faces/edges/vertices of fixtures (or on the whole model when entities is
    None): {'F': (Fx, Fy, Fz) N, 'Fres', 'model_F': (...) whole model, 'M_origin': moment of the
    selection's nodal reaction forces about the global origin in N.m (computed here from the
    per-node reactions; solids carry no nodal moments; None when the nodes of the selection cannot
    be listed)}. Edges of SURFACE bodies (shell fixtures) work: get them with
    edges(doc, kind="surface"). 'F' is SOLIDWORKS' own total for the selection
    (GetReactionForcesAndMomentsWithSelections).
    The reaction is the force the SUPPORT exerts on the model: reactions + applied loads = 0."""
    np = _np()
    for _ in range(2):                     # error 1 ('no results') came once on good results and not again
        r = s.results.GetReactionForcesAndMomentsWithSelections(1, None, 0, _ents(_lst(entities)) if entities is not None else None, None, None, 0)
        per_node, tot, each, err = r
        if err != 1:
            break
        time.sleep(1)
    if err:
        raise SwxError("reactions failed: swsResultsError_e=%s" % err)
    a = np.array(per_node, dtype=float).reshape(-1, 9)
    idx = _index(s)
    _, xyz = nodes(s)
    M = None
    rows = []
    try:
        if entities is not None:
            keep = set(_entity_nodes(s, entities))
            a = a[[int(n) in keep for n in a[:, 0]]]
        rows = [idx[int(n)] for n in a[:, 0]]
        # moment about the origin = sum r x F  (+ the nodal reaction moments shells and beams carry)
        M = (np.cross(xyz[rows] * 1e-3, a[:, 1:4]).sum(axis=0) + a[:, 5:8].sum(axis=0)) if len(rows) else np.zeros(3)
    except SwxError:
        pass              # the entity's nodes could not be listed (curved surface-body edge): F is still right
    F = tuple(float(x) for x in (tot[0:3] if entities is not None else tot[8:11]))
    return {"F": F, "Fres": math.sqrt(sum(c * c for c in F)), "model_F": tuple(float(x) for x in tot[8:11]),
            "M_origin": None if M is None else tuple(float(x) for x in M), "nodes": len(rows)}


def applied(s):
    """Resultant of the loads applied through these helpers: {'F': N, 'M_origin': N.m about the
    global origin (forces acting at face centroids + torques/couples), 'unknown': loads whose
    resultant is not known here (gravity, loads on edges/vertices)}."""
    F, M, unk = [0.0] * 3, [0.0] * 3, []
    for l in s.loads:
        if l["kind"] == "gravity":
            unk.append("gravity")
            continue
        if l["kind"] == "torque":
            unk.append("torque %.6g N.m (axis direction not resolved here)" % l["T"])
            continue
        f = l["F"]
        for k in range(3):
            F[k] += f[k]
            M[k] += l["M"][k]
        if l["at"] is not None:
            r = [c * 1e-3 for c in l["at"]]
            M[0] += r[1] * f[2] - r[2] * f[1]
            M[1] += r[2] * f[0] - r[0] * f[2]
            M[2] += r[0] * f[1] - r[1] * f[0]
        elif any(f):
            unk.append("moment arm of a %s" % l["kind"])
    return {"F": tuple(F), "M_origin": tuple(M), "unknown": unk}


def equilibrium(s, tol=0.01):
    """Global equilibrium check: whole-model reaction + applied load = 0.
    Returns {'ok', 'reaction_F', 'applied_F', 'force_error' (|R + F| / max(|F|, |R|)),
    'reaction_M', 'applied_M', 'moment_error', 'notes'}. For torques the reaction moment about the
    origin is compared with the applied torque magnitudes. Run after every solve: a force error
    means a load was applied per item instead of total, a pressure on the wrong face area, the
    wrong unit, or a load that the fixture swallowed (applied on a fixed face)."""
    np = _np()
    R = reactions(s)
    A = applied(s)
    n = lambda v: math.sqrt(sum(c * c for c in v))
    T = sum(abs(l["T"]) for l in s.loads if l["kind"] == "torque")
    grav = [l for l in s.loads if l["kind"] == "gravity"]
    notes = [u for u in A["unknown"] if u != "gravity"]
    AF = list(A["F"])
    if grav:
        dens = {material_props(s, i)["density"] for i in range(len(solid_bodies(s)))}
        if len(dens) == 1 and None not in dens:
            mass = dens.pop() * mass_props(s.doc)["volume_mm3"] * 1e-9
            for l in grav:
                for k in range(3):
                    AF[k] += mass * l["g"][k]
            notes.append("weight = study density x CAD volume = %.6g kg x g" % mass)
        else:
            notes.append("gravity with several densities: weight not added, compare reactions by hand")
    _, xyz = nodes(s)
    size = float(np.linalg.norm(xyz.max(axis=0) - xyz.min(axis=0))) * 1e-3          # model diagonal, m
    Msc = n(A["M_origin"]) / (size / 2) if size else 0.0          # a pure applied moment (remote_load moment): no net force
    scale = max(n(AF), n(R["model_F"]) if any(AF) else 0.0, T / (size / 2) if size else 0.0, Msc, 1e-12)
    ferr = n([R["model_F"][k] + AF[k] for k in range(3)]) / scale
    out = {"reaction_F": R["model_F"], "applied_F": tuple(AF), "force_error": ferr, "reaction_M": R["M_origin"],
           "applied_M": A["M_origin"], "notes": notes}
    if T:
        out["applied_torque"] = T
        out["moment_error"] = abs(n(R["M_origin"]) - T) / T if not any(AF) else None
    else:
        ms = max(n(A["M_origin"]), n(R["M_origin"]), scale * size, 1e-12)        # N.m; a pure axial load has M = 0
        known = not any("moment arm" in u for u in A["unknown"]) and not grav
        out["moment_error"] = n([R["M_origin"][k] + A["M_origin"][k] for k in range(3)]) / ms if known else None
    out["ok"] = bool(ferr <= tol and (out["moment_error"] is None or out["moment_error"] <= max(tol, 0.02)))
    return out


def free_body(s, entities):
    """Free-body force on faces / edges / vertices: (Fx, Fy, Fz, Fres) N - the force the selection
    receives from loads and supports acting there (on a loaded face: the applied load; on a
    fixture: the reaction). Needs the study option 'compute free body forces' (on by default)."""
    a, err = s.results.GetFreeBodyForcesAndMoments(None, None, _ents(_lst(entities)), 0, 0)
    if err:
        raise SwxError("free body forces failed: swsResultsError_e=%s" % err)
    return tuple(a[:4])


# ---------------------------------------------------------------- shell stresses (top / bottom / membrane / bending)
_TENSOR = ("SX", "SY", "SZ", "TXY", "TXZ", "TYZ")


def _derived(T, comp):
    """Component of n x 6 tensors (SX SY SZ TXY TXZ TYZ)."""
    np = _np()
    if comp in _TENSOR:
        return T[:, _TENSOR.index(comp)]
    if comp == "VON":
        return np.sqrt(0.5 * ((T[:, 0] - T[:, 1]) ** 2 + (T[:, 1] - T[:, 2]) ** 2 + (T[:, 2] - T[:, 0]) ** 2)
                       + 3 * (T[:, 3] ** 2 + T[:, 4] ** 2 + T[:, 5] ** 2))
    if comp in ("P1", "P2", "P3", "INT"):
        M = np.zeros((len(T), 3, 3))
        M[:, 0, 0], M[:, 1, 1], M[:, 2, 2] = T[:, 0], T[:, 1], T[:, 2]
        M[:, 0, 1] = M[:, 1, 0] = T[:, 3]
        M[:, 0, 2] = M[:, 2, 0] = T[:, 4]
        M[:, 1, 2] = M[:, 2, 1] = T[:, 5]
        ok = ~np.isnan(M).any(axis=(1, 2))
        w = np.full((len(T), 3), np.nan)
        w[ok] = np.linalg.eigvalsh(M[ok])                        # ascending: P3, P2, P1
        return {"P1": w[:, 2], "P2": w[:, 1], "P3": w[:, 0], "INT": w[:, 2] - w[:, 0]}[comp]
    raise SwxError("shell_stress components: %s, VON, P1, P2, P3, INT" % (_TENSOR,))


def shell_tensors(s):
    """(top, bottom): node-averaged stress tensors on the two faces of the shell elements, each an
    n x 6 array (SX SY SZ TXY TXZ TYZ, MPa, global axes) aligned with nodes(s); rows of nodes that
    belong to no shell element (the solid part of a mixed mesh) are NaN.
    One call of ICWResults.GetStressTensorValuesForAllNodesOfElement for ALL elements (calling it
    per element takes seconds each and times out); GetStress / GetStressForEntities3 return the
    top face whatever shell-face argument they are given."""
    if "shell_T" not in s._c:
        np = _np()
        conn, _ = elements(s)
        a, err = s.results.GetStressTensorValuesForAllNodesOfElement(list(range(1, len(conn) + 1)), 3, 1, 0)
        if err or a is None:
            raise SwxError("GetStressTensorValuesForAllNodesOfElement failed: swsNodalResultsOfElementError_e=%s" % err)
        a = np.array(a, dtype=float).reshape(-1, 9)              # element, face (0 top / 1 bottom), node, 6 stresses
        idx = _index(s)
        n = len(idx)
        el, face = a[:, 0].astype(int), a[:, 1].astype(int)
        # solid elements have one row per node (face 0 only): keep elements that have both faces
        both = np.isin(el, np.unique(el[face == 1]))
        out = []
        for f in (0, 1):
            k = both & (face == f)
            rows = np.array([idx[int(x)] for x in a[k, 2]], dtype=int)
            S, cnt = np.zeros((n, 6)), np.zeros(n)
            np.add.at(S, rows, a[k, 3:9])
            np.add.at(cnt, rows, 1.0)
            with np.errstate(invalid="ignore", divide="ignore"):
                out.append(S / cnt[:, None])
        s._c["shell_T"] = tuple(out)
    return s._c["shell_T"]


def shell_stress(s, comp, where=None):
    """Stress of a SHELL at its two faces and split into membrane and bending parts - the 'Top',
    'Bottom', 'Membrane', 'Bending' choices of the stress plot's shell-face option:
        membrane = (top + bottom) / 2,   bending = (top - bottom) / 2     (as TENSORS; VON, P1-P3
        and INT are then computed from the membrane / bending tensor, like SOLIDWORKS does).
    comp: SX SY SZ TXY TXZ TYZ VON P1 P2 P3 INT (MPa, node-averaged, global axes).
    where: None -> {'top', 'bottom', 'membrane', 'bending'} arrays aligned with nodes(s) (NaN off
        the shells); a node NUMBER; or a point (x, y, z) mm -> the nearest shell node. For a node /
        point the dict holds floats plus 'node' and 'at'.
    "Bending stress" in a task description = the 'bending' value (signed: it is the TOP-face
    bending part; the bottom face has the opposite sign). Which face is 'top' follows the shell's
    orientation (flip shell elements in the UI): report |value| or say which face."""
    np = _np()
    c = comp.upper()
    top, bot = shell_tensors(s)
    vals = {"top": _derived(top, c), "bottom": _derived(bot, c), "membrane": _derived((top + bot) / 2, c),
            "bending": _derived((top - bot) / 2, c)}
    if where is None:
        return vals
    ids, xyz = nodes(s)
    if isinstance(where, (int, np.integer)):
        i = _index(s)[int(where)]
    else:
        ok = ~np.isnan(top[:, 0])
        cand = np.nonzero(ok)[0]
        if not len(cand):
            raise SwxError("the mesh has no shell elements")
        d = ((xyz[cand] - np.array(where, dtype=float)) ** 2).sum(axis=1)
        i = int(cand[int(d.argmin())])
    out = {k: float(v[i]) for k, v in vals.items()}
    out.update(node=int(ids[i]), at=tuple(float(x) for x in xyz[i]))
    return out


# ---------------------------------------------------------------- factor of safety
def fos_min(s, criterion="von_mises"):
    """Minimum factor of safety of the model as SOLIDWORKS computes it (yield / max von Mises for
    the default criterion): {'min', 'max'}. It includes stress singularities at fixtures - see
    fos_at / fos_on for a location."""
    code = {"von_mises": 0, "tresca": 1, "mohr_coulomb": 2, "max_normal": 3, "automatic": 4}[criterion]
    a, err = s.results.GetMinMaxFactorOfSafety2(True, None, code, 0, 1, 0)
    if err or a is None:
        raise SwxError("factor of safety failed: swsFosPlotErrorCode_e=%s (yield strength defined?)" % err)
    return {"min": a[0], "max": a[1]}


def _yield(s, yield_strength):
    if yield_strength is not None:
        return float(yield_strength)
    ys = {v for v in s.yields.values() if v}
    if not ys:
        ys = {material_props(s, i).get("yield") for i in range(len(solid_bodies(s)))} - {None, 0.0}
    if len(ys) != 1:
        raise SwxError("give yield_strength= of the body the location is in (bodies have %s)" % sorted(ys, key=str))
    return ys.pop()


def fos_at(s, point, yield_strength=None, **kw):
    """Factor of safety at a point: yield strength / von Mises there (probe arguments apply)."""
    return _yield(s, yield_strength) / probe(s, "VON", point, **kw)["value"]


def fos_on(s, entity, yield_strength=None):
    """Lowest factor of safety over the nodes of a face / edge: yield / max von Mises on it."""
    return _yield(s, yield_strength) / max(v for _, _, v in values_on(s, "VON", entity))


# ---------------------------------------------------------------- plots
def plot(s, comp, path, view="iso", size=(1400, 1000), deformed=True):
    """PNG of a result plot (stress / displacement / strain component, or 'FOS'), in a standard
    view, with the SOLIDWORKS legend (units N/mm^2 and mm). LOOK at it: the deformed shape shows at
    once a load in the wrong direction or a fixture on the wrong face."""
    from PIL import Image
    r = s.results
    c = comp.upper()
    if c == "FOS":
        p, err = r.CreatePlot(4, 0, 0, False, 0)
    else:
        c, kind = _kind(c)
        if kind == "disp":
            p, err = r.CreatePlot(1, DISP[c], 0, False, 0)
        elif kind == "stress":
            p, err = r.CreatePlot(2, STRESS[c], 3, False, 0)
        else:
            p, err = r.CreatePlot(3, STRAIN[c], 0, False, 0)
    if p is None or err:
        raise SwxError("CreatePlot failed: swsResultPlotErrorCode_e=%s" % err)
    p = cwi(p, "ICWPlot")
    p.ActivatePlot()
    doc = s.doc
    doc.ShowNamedView2("", VIEWS[view])
    doc.ViewZoomtofit2()
    doc.GraphicsRedraw2()
    path = os.path.abspath(path)
    bmp = os.path.splitext(path)[0] + ".bmp"
    if not doc.SaveBMP(bmp, size[0], size[1]):
        raise SwxError("SaveBMP failed")
    Image.open(bmp).save(path)
    os.remove(bmp)
    return path


# ---------------------------------------------------------------- reruns, convergence
_LBC_TYPES = {1: ("pressure", "ICWPressure"), 2: ("restraint", "ICWRestraint"), 3: ("force", "ICWForce"),
              4: ("gravity", "ICWGravity"), 11: ("remote", "ICWRemoteLoad"), 13: ("bearing", "ICWBearingLoad")}


def study_loads(s):
    """[{'name', 'kind' ('force' | 'pressure' | 'restraint' | 'gravity' | 'remote' ...), 'suppressed',
    'obj' (typed ICWForce / ICWPressure / ICWRestraint ...)}] of every load and fixture in the study,
    in creation order - the way to get at the loads of a duplicated or an existing study."""
    out = []
    lm = s.lbc
    for i in range(lm.Count):
        o, err = lm.GetLoadsAndRestraints(i, 0)
        g = cwi(o, "ICWLoadsAndRestraints")
        kind, iface = _LBC_TYPES.get(g.Type, ("type %s" % g.Type, None))
        out.append({"name": g.Name, "kind": kind, "suppressed": bool(g.State), "obj": cwi(o, iface) if iface else g})
    return out


def suppress_load(s, name, suppressed=True):
    """Suppress / unsuppress a load or fixture by its name in the study tree ('Force-1', 'Fixed-1')."""
    for l in study_loads(s):
        if l["name"] == name:
            if l["suppressed"] != bool(suppressed):
                o, err = s.lbc.GetLoadsAndRestraints([x["name"] for x in study_loads(s)].index(name), 0)
                cwi(o, "ICWLoadsAndRestraints").SuppressUnSuppress()
            return
    raise SwxError("no load/fixture named %r; have %s" % (name, [l["name"] for l in study_loads(s)]))


def set_load_value(s, load, value):
    """Change a load, e.g. in a duplicated study (get its objects with study_loads): value is
    a number for a normal force / torque (N, N.m) or a pressure (MPa, signed as in pressure()),
    or a 3-tuple of components (N) for a force made with force(). The load record used by
    equilibrium() is updated only when the study has ONE load of that kind - otherwise the
    record is marked out of date (s.loads_known = False: run() then skips its equilibrium check;
    compare reactions by hand). Then run() again (the mesh stays valid)."""
    if hasattr(load, "PressureBeginEdit"):
        load.PressureBeginEdit()
        load.Unit = 0
        old = load.Value
        load.Value = float(value) * 1e6
        e = load.PressureEndEdit()
        k, kinds = (float(value) * 1e6 / old if old else None), ("pressure",)
    elif isinstance(value, (list, tuple)):
        load.ForceBeginEdit()
        load.SetForceComponentValues2(bool(value[0]), bool(value[1]), bool(value[2]), *[float(c) for c in value])
        e = load.ForceEndEdit()
        k, kinds = None, ()
        hits = [l for l in s.loads if l["kind"] == "force"]
        if len(hits) == 1:
            hits[0]["F"] = tuple(float(c) for c in value)
        elif hits:
            s.loads_known = False       # which record belongs to this load is not known
    else:
        load.ForceBeginEdit()
        old = load.NormalForceOrTorqueValue
        load.NormalForceOrTorqueValue = float(value)
        e = load.ForceEndEdit()
        k, kinds = (float(value) / old if old else None), ("normal_force", "torque")
    if e:
        raise SwxError("EndEdit failed: %s" % e)
    hits = [l for l in s.loads if l["kind"] in kinds]
    if k is not None and len(hits) == 1:
        l = hits[0]
        l["F"] = tuple(c * k for c in l["F"])
        if "T" in l:
            l["T"] *= k
    elif kinds and (len(hits) > 1 or k is None):
        s.loads_known = False
    s._c.clear()


def convergence(s, quantity, sizes, **mesh_kw):
    """h-convergence: re-mesh the study with each global element size in `sizes` (mm, coarse to
    fine), re-run, and evaluate quantity(s) (any function of the study returning a number, e.g.
    lambda s: probe(s, "SX", (100, 12.5, 0))["value"]). Returns [{'size', 'nodes', 'value',
    'change_pct' (against the previous, coarser mesh), 'seconds'}]. The study is left with the LAST
    mesh. A value still changing by more than a few % is not converged - or sits on a stress
    singularity (sharp re-entrant corner, edge of a fixture), where it never converges."""
    out, prev = [], None
    for h in sizes:
        mi = mesh(s, size=h, **mesh_kw)
        r = run(s)
        v = float(quantity(s))
        out.append({"size": h, "nodes": mi["nodes"], "value": v, "seconds": r["seconds"],
                    "change_pct": None if prev in (None, 0) else 100.0 * (v - prev) / abs(prev)})
        prev = v
    return out


def cleanup_results(s_or_dir, keep=()):
    """Delete the result files of a study (or every file in a results folder) - .CWR files are
    large. keep = file extensions to keep, e.g. ('.CWR',)."""
    d = s_or_dir if isinstance(s_or_dir, str) else s_or_dir.results_dir
    stem = None if isinstance(s_or_dir, str) else "-" + s_or_dir.name + "."
    n = 0
    if d and os.path.isdir(d):
        for f in os.listdir(d):
            if (stem is None or stem.lower() in f.lower()) and os.path.splitext(f)[1].upper() not in [k.upper() for k in keep]:
                try:
                    os.remove(os.path.join(d, f))
                    n += 1
                except OSError:
                    pass
    return n


# ================================================================ FREQUENCY, BUCKLING, THERMAL, CONNECTORS, BEAMS ================================================================
# frequency, buckling, thermal (steady / transient), thermal stress, beams and trusses, adaptive meshing,
# connectors and special loads. Same conventions: mm, N, MPa, N.m; temperatures in deg C, conductivity
# W/(m.K), specific heat J/(kg.K), convection W/(m^2.K), heat flux W/m^2, heat power W, time s.

# ---------------------------------------------------------------- frequency / buckling
def frequency_options(s, modes=None, upper_bound=None, soft_spring=None, solver=None):
    """Frequency study properties. modes = number of frequencies to compute (default of a new study:
    5); upper_bound (Hz) = compute all modes below it instead. soft_spring: stabilise an
    unrestrained model (not needed: rigid-body modes come out as ~0 Hz modes anyway).
    solver: None keeps, 1 Direct Sparse, 2 FFEPlus, 7 Intel Direct Sparse.
    Buckling study: modes = number of buckling modes. Returns the settings read back."""
    o = s.options
    if s.kind == "buckling":
        if modes is not None:
            o.BucklingModes = int(modes)
        if soft_spring is not None:
            o.UseSoftSpring2 = bool(soft_spring)
        if solver is not None:
            o.SolverType = int(solver)
        return {"modes": o.BucklingModes, "soft_spring": bool(o.UseSoftSpring2), "solver": o.SolverType}
    if s.kind != "frequency":
        raise SwxError("frequency_options: study %r is a %s study" % (s.name, s.kind))
    if upper_bound is not None:
        o.Options = 1
        o.UpperBoundFrequency = upper_bound
    elif modes is not None:
        o.Options = 0
        o.NoOfFrequencies = int(modes)
    if soft_spring is not None:
        o.UseSoftSpring2 = bool(soft_spring)
    if solver is not None:
        o.SolverType = int(solver)
    return {"modes": o.NoOfFrequencies, "by_upper_bound": bool(o.Options), "upper_bound": o.UpperBoundFrequency,
            "soft_spring": bool(o.UseSoftSpring2), "solver": o.SolverType}


def frequencies(s, rigid_tol=1e-3):
    """Natural frequencies of a solved frequency study: [{'mode', 'hz', 'rad_s', 'period_s',
    'rigid'}], ascending. 'rigid' marks rigid-body modes (frequency ~ 0 against the first
    elastic one: an unrestrained body has 6, a body free to move in k directions k)."""
    a, err = s.results.GetResonantFrequencies(0)
    if err or a is None:
        raise SwxError("GetResonantFrequencies failed: swsResultsError_e=%s (run the frequency study first)" % err)
    a = list(a)
    out = [{"mode": int(a[i]), "rad_s": float(a[i + 1]), "hz": float(a[i + 2]), "period_s": float(a[i + 3])}
           for i in range(0, len(a) - 3, 4)]
    top = max([m["hz"] for m in out] or [0.0])
    for m in out:
        m["rigid"] = bool(m["hz"] <= rigid_tol * top)
    return out


def mass_participation(s):
    """Mass participation of each mode in the global X, Y, Z directions (normalised: fraction of the
    total mass, 0..1): [{'mode', 'x', 'y', 'z'}] plus a last entry {'mode': 'sum', ...}. A rule
    of thumb for dynamic studies is that the modes kept should sum to >= 0.8 in each direction
    of interest."""
    a, err = s.results.GetMassParticipation(0)
    if err or a is None:
        raise SwxError("GetMassParticipation failed: swsResultsError_e=%s" % err)
    a = [float(x) for x in a]
    n = len(frequencies(s))
    w = len(a) // n if n else 0
    out = []
    for i in range(n):
        r = a[i * w:(i + 1) * w]
        x, y, z = r[-3:]
        out.append({"mode": i + 1, "x": x, "y": y, "z": z})
    out.append({"mode": "sum", "x": sum(m["x"] for m in out), "y": sum(m["y"] for m in out), "z": sum(m["z"] for m in out)})
    return out


def mode_shape(s, mode=1):
    """Where a mode moves most: {'mode', 'hz', 'max' (normalised amplitude, no physical unit),
    'max_at' (mm), 'max_node', 'direction' (unit vector of the motion there), 'main_axis'
    ('X' | 'Y' | 'Z': the global direction with the largest motion over the model)}. Mode shape
    amplitudes are RELATIVE (mass-normalised): only their ratios and the location of the maximum
    mean something. The full shape: nodal(s, 'UX', step=mode) etc."""
    np = _np()
    U = np.column_stack([nodal(s, c, step=mode) for c in ("UX", "UY", "UZ")])
    r = np.linalg.norm(U, axis=1)
    ids, xyz = nodes(s)
    i = int(r.argmax())
    f = [m for m in frequencies(s) if m["mode"] == mode]
    return {"mode": mode, "hz": f[0]["hz"] if f else None, "max": float(r[i]), "max_at": tuple(float(c) for c in xyz[i]),
            "max_node": int(ids[i]), "direction": tuple(float(c) for c in U[i] / (r[i] or 1.0)),
            "main_axis": "XYZ"[int((U ** 2).sum(axis=0).argmax())]}


def buckling_factors(s):
    """Buckling load factors (BLF) of a solved buckling study, mode 1 first: critical load =
    BLF x applied load. |BLF| < 1: buckles under the applied load; negative: buckles when the
    load is reversed. Design to BLF well above 1 (linear buckling is non-conservative)."""
    a, err = s.results.GetBucklingLoadFactors(0)
    if err or a is None:
        raise SwxError("GetBucklingLoadFactors failed: swsResultsError_e=%s (run the buckling study first)" % err)
    a = [float(x) for x in a]
    n = steps(s)
    if n and len(a) == 2 * n:                    # (mode, factor) pairs
        return a[1::2]
    return a


# ---------------------------------------------------------------- thermal
def thermal_options(s, transient=False, total_time=None, time_step=None, solver=None, initial_from=None):
    """Thermal study type: steady state (default of a new thermal study) or transient with
    total_time and time_step in seconds (results are saved at every step: steps(s), times(s),
    set_step). A transient study needs an initial temperature: temperature(s, bodies..., T,
    initial=True) or initial_from = name of a solved thermal study. Needs density and specific
    heat in the material (steady state: conductivity only)."""
    if s.kind != "thermal":
        raise SwxError("thermal_options: study %r is a %s study" % (s.name, s.kind))
    o = s.options
    o.SolutionType = 0 if transient else 1
    if transient:
        if not total_time or not time_step:
            raise SwxError("a transient thermal study needs total_time and time_step (s)")
        o.TotalTime = float(total_time)
        o.TimeIncrement = float(time_step)
    if initial_from:
        o.UseTemperatureFromThermalStudy2 = True
        o.ThermalStudyNameUsedForInitialTemperature = initial_from
    if solver is not None:
        o.SolverType = int(solver)
    return {"transient": o.SolutionType == 0, "total_time": o.TotalTime, "time_step": o.TimeIncrement}


def _edit(obj, prefix):
    getattr(obj, prefix + "BeginEdit")()
    return lambda: getattr(obj, prefix + "EndEdit")()


def temperature(s, entities, value, initial=False):
    """Prescribed temperature (deg C) on faces / edges / vertices / bodies of a thermal study - or,
    with initial=True, the initial temperature of a transient study (select the bodies: e.g.
    bodies(doc)[0], or all faces). In a STATIC study the same call defines a temperature load
    (uniform temperature of the selected bodies / faces; the strain-free reference is
    thermal_load(s, zero_strain=...))."""
    o, err = s.lbc.AddTemperature(_ents(entities), 0)
    if o is None or err:
        raise SwxError("AddTemperature failed: swsTemperatureError_e=%s" % err)
    o = cwi(o, "ICWTemperature")
    o.TemperatureBeginEdit()
    if s.kind == "thermal":
        o.TemperatureType = 0 if initial else 1
    o.Unit = 2                                   # Celsius
    o.TemperatureValue = float(value)
    e = o.TemperatureEndEdit()
    if e:
        raise SwxError("TemperatureEndEdit failed: swsTemperatureEndEditError_e=%s" % e)
    return o


def convection(s, faces_, h, ambient):
    """Convection on faces: film coefficient h in W/(m^2.K), bulk ambient temperature in deg C."""
    o, err = s.lbc.AddConvection(_ents(faces_), 0)
    if o is None or err:
        raise SwxError("AddConvection failed: swsConvectionError_e=%s" % err)
    o = cwi(o, "ICWConvection")
    o.ConvectionBeginEdit()
    o.Unit = 0                                   # SI: W/(m^2.K), Kelvin
    o.ConvectionCoefficient = float(h)
    o.BulkAmbientTemperature = float(ambient) + 273.15
    e = o.ConvectionEndEdit()
    if e:
        raise SwxError("ConvectionEndEdit failed: swsConvectionEndEditError_e=%s" % e)
    return o


def heat_flux(s, faces_, value):
    """Heat flux into faces, W/m^2 (positive = heat entering the body)."""
    o, err = s.lbc.AddHeatFlux(_ents(faces_), 0)
    if o is None or err:
        raise SwxError("AddHeatFlux failed: swsHeatFluxError_e=%s" % err)
    o = cwi(o, "ICWHeatFlux")
    o.HeatFluxBeginEdit()
    o.Unit = 0
    o.HFValue = float(value)
    e = o.HeatFluxEndEdit()
    if e:
        raise SwxError("HeatFluxEndEdit failed: swsHeatFluxEndEditError_e=%s" % e)
    return o


def heat_power(s, entities, value):
    """Heat power in W on faces / edges / vertices (a surface or point source) or on BODIES
    (volumetric heat generation, spread over the volume). TOTAL over the selection as SOLIDWORKS
    applies it ('per item' when several entities are selected: each gets the value)."""
    o, err = s.lbc.AddHeatPower(_ents(entities), 0)
    if o is None or err:
        raise SwxError("AddHeatPower failed: swsHeatPowerError_e=%s" % err)
    o = cwi(o, "ICWHeatPower")
    o.HeatPowerBeginEdit()
    o.Unit = 0
    o.HPValue = float(value)
    e = o.HeatPowerEndEdit()
    if e:
        raise SwxError("HeatPowerEndEdit failed: swsHeatPowerEndEditError_e=%s" % e)
    return o


def radiation(s, faces_, emissivity, ambient, view_factor=1.0):
    """Surface-to-ambient radiation on faces: emissivity (0..1), ambient temperature deg C, view
    factor. q = sigma * emissivity * F * (T^4 - Tamb^4), absolute temperatures."""
    o, err = s.lbc.AddRadiation(0, _ents(faces_), 0)
    if o is None or err:
        raise SwxError("AddRadiation failed: swsRadiationError_e=%s" % err)
    o = cwi(o, "ICWRadiation")
    o.RadiationBeginEdit()
    o.Unit = 0
    o.Emmisivity = float(emissivity)
    o.ViewFactor = float(view_factor)
    o.AmbientTemperature = float(ambient) + 273.15
    e = o.RadiationEndEdit()
    if e:
        raise SwxError("RadiationEndEdit failed: swsRadiationEndEditError_e=%s" % e)
    return o


def times(s):
    """Time (s) of each result step of a transient study (frequency of each step for harmonic)."""
    if s.kind == "thermal":
        # GetTimeOrFrequencyAtEachStep2 answers error 4 for thermal studies: step i is at i x time increment
        o = s.options
        return [o.TimeIncrement * (i + 1) for i in range(steps(s))] if o.SolutionType == 0 else [0.0]
    a, err = s.results.GetTimeOrFrequencyAtEachStep2(False, 0)
    if err or a is None:
        raise SwxError("GetTimeOrFrequencyAtEachStep2 failed: swsResultsError_e=%s" % err)
    return [float(x) for x in a]


def heat_power_through(s, entities, step=None):
    """Heat power (W) through faces of a solved thermal study - the 'List Heat Power' tool:
    {'net' (W; positive = heat ENTERING the body through the selection), 'in', 'out', 'raw'}."""
    st = int(step or s.step)
    a, err = s.results.GetHeatPowerOrEnergy2(False, _ents(_lst(entities)), 0, st, st, 0)
    if err or a is None:
        raise SwxError("GetHeatPowerOrEnergy2 failed: swsResultsError_e=%s" % err)
    a = [float(x) for x in a]
    return {"in": a[0], "out": a[1], "net": a[2] if len(a) > 2 else a[0] - a[1], "raw": a}


def thermal_load(s, source=None, time_step=1, zero_strain=None):
    """Thermal effects of a STATIC (or frequency / buckling) study - the 'Flow/Thermal Effects' tab:
      source=None      : 'Input temperature' - the temperatures given in this study with
                         temperature(s, entities, T) are the load;
      source='<study>' : temperatures of that solved THERMAL study (same mesh type; time_step for
                         a transient one).
    zero_strain: reference temperature at zero strain, deg C (default of a new study: 25 C =
    298 K). Thermal strain = alpha (T - zero_strain); give alpha in material_custom(...).
    Returns {'source', 'study', 'time_step', 'zero_strain'}."""
    o = s.options
    if source is None:
        o.ThermalResults = 0
    else:
        o.ThermalResults = 1
        o.ThermalStudyName = source
        o.TimeStep = int(time_step)
    if zero_strain is not None:
        o.SetZeroStrainTemperature(float(zero_strain), 2)
    z = o.GetZeroStrainTemperature(0.0, 0)
    return {"source": "input" if o.ThermalResults == 0 else "thermal study", "study": o.ThermalStudyName,
            "time_step": o.TimeStep, "zero_strain": z}


# ---------------------------------------------------------------- adaptive meshing, mesh quality

def adaptive(s, method="p", accuracy=None, bias=None, max_loops=None, coarsening=None,
             p_criterion=None, p_change=None, p_start=None, p_max=None, p_loops=None):
    """Adaptive solution of a STATIC SOLID study. method 'p' (raise the polynomial order of the
    elements, same mesh), 'h' (refine the mesh where the error is high) or None (off). Only the
    settings you pass are changed (None = keep the study's defaults - the combination that ran
    cleanly here). h: accuracy = target accuracy % (slider), bias 0 local .. 100 global, max_loops
    <= 5, coarsening. p: p_criterion 0 total strain energy | 1 RMS resultant displacement | 2 RMS
    von Mises stress, stop when the change is <= p_change %, p_start (2), p_max (<= 5), p_loops
    (<= 4). MEASURED on this install: 'p' with default settings solves and changes the result
    (adaptive_history(s) shows the orders); after changing p settings RunAnalysis returned error
    24 once the loops were done; 'h' is accepted but RunAnalysis() solves a single time - no mesh
    refinement happens through the API. For convergence work use convergence() + mesh_control().
    The p-method refuses large displacement, cyclic symmetry, no-penetration contact, remote loads
    and connectors (swsRunAnalysisError_e 26..29)."""
    o = s.options
    o.AdaptiveMethodType = {None: 0, "none": 0, "h": 1, "p": 2}[method]
    for k, v in (("HAdaptiveTargetAccuracy", accuracy), ("HAdaptiveAccuracyBias", bias), ("HAdaptiveMaxNoIterations", max_loops),
                 ("HAdaptiveMeshCoarsening2", coarsening), ("PAdaptiveConvergenceCriteria", p_criterion), ("PAdaptiveErrorLimit", p_change),
                 ("PAdaptiveStartingPOrder", p_start), ("PAdaptiveMaxPOrder", p_max), ("PAdaptiveMaxIterations", p_loops)):
        if v is not None:
            setattr(o, k, v)
    return o.AdaptiveMethodType


def adaptive_history(s):
    """What the p-adaptive loops did, read from the solver's .OUT text in the result folder (the
    convergence GRAPH has no API): {'loops': n, 'max_order': [...], 'change_pct': [...], 'lines'}.
    Each loop prints 'Max. Polynomial Order' and the change of the convergence quantity in %.
    Empty = the .OUT file has no loop table (it is deleted when a run fails).
    h-adaptive: see simulation.md - RunAnalysis() through the API solved ONCE on this install
    (no refinement loops); use convergence() / mesh_control() instead."""
    import glob, re
    out = {"loops": 0, "max_order": [], "change_pct": [], "lines": []}
    for p in glob.glob(os.path.join(s.options.ResultFolder, "*.OUT")):
        if not os.path.basename(p).lower().endswith("-" + s.name.lower() + ".out"):
            continue
        for ln in _read_text(p).splitlines():
            if re.search(r"(?i)polynomial order|changing\(%\)|elements updated", ln):
                out["lines"].append(" ".join(ln.split()))
                m = re.search(r"(?i)max\. polynomial order[ .]*=\s*(\d+)", ln)
                if m:
                    out["max_order"].append(int(m.group(1)))
                m = re.search(r"(?i)changing\(%\)[ .]*=\s*([-+0-9.eE]+)", ln)
                if m:
                    out["change_pct"].append(float(m.group(1)))
    out["loops"] = len(out["max_order"])
    return out


def mesh_quality(s):
    """Mesh quality numbers of the study's current mesh: {'nodes', 'elements', 'max_aspect'
    (largest element aspect ratio), 'worst_jacobian' (largest Jacobian ratio), 'jacobian_points'}.
    Good: aspect ratio < 5 for most elements, Jacobian ratio <= 40 and never negative; draft
    elements have straight edges, so their Jacobian ratio is 1 (help: Mesh Quality Checks)."""
    m = s.cwmesh
    out = {"nodes": m.NodeCount, "elements": m.ElementCount, "max_aspect": m.MaxAspectRatio}
    for k, f in (("worst_jacobian", lambda: m.GetWorstJacobianRatio()), ("jacobian_points", lambda: m.JacobianPoints)):
        try:
            out[k] = f()
        except Exception:
            out[k] = None
    return out


# ---------------------------------------------------------------- symmetry, special loads

def cyclic_symmetry(s, face1, face2, axis):
    """Cyclic (circular) symmetry fixture on the two cut faces of a sector of a revolved pattern;
    axis = reference axis name / object ('Axis1'). The sector angle must divide 360. Static only;
    not with the p-adaptive method. Loads on the sector are loads PER SECTOR."""
    r, err = s.lbc.AddCyclicSymmetryRestraint(_raw(face1), _raw(face2), _ref(s.doc, axis), 0)
    if r is None or err:
        raise SwxError("AddCyclicSymmetryRestraint failed: swsCyclicRestraintError_e=%s" % err)
    return cwi(r, "ICWRestraint")


def centrifugal(s, axis, omega=0.0, alpha=0.0):
    """Centrifugal load on the whole model about `axis` (reference axis name/object, or a
    cylindrical face): omega = angular velocity in rad/s, alpha = angular acceleration in rad/s^2.
    Needs the material density. One per study."""
    ax = _ref(s.doc, axis) if isinstance(axis, str) else _raw(axis)
    c, err = s.lbc.AddCentrifugalForce(ax, 0)
    if c is None or err:
        raise SwxError("AddCentrifugalForce failed: swsCentrifugalForceError_e=%s (1 = needs axis, edge or cylindrical face, 4 = already defined)" % err)
    c = cwi(c, "ICWCentriFugalForce")
    c.CFForceBeginEdit()
    c.Unit = 0                                   # SI: rad/s, rad/s^2
    c.AngularVelocity = float(omega); c.AngularAcceleration = float(alpha)
    e = c.CFForceEndEdit()
    if e:
        raise SwxError("CFForceEndEdit failed: %s" % e)
    s.loads_known = False                        # resultant not tracked: run() skips the equilibrium check
    return c


def bearing_load(s, faces_, csys, fx=0.0, fy=0.0, parabolic=False):
    """Bearing load (N) on cylindrical faces: a sinusoidal (default) or parabolic pressure over the
    half of the hole that the force pushes against. csys = a coordinate-system feature whose Z axis
    is the hole axis; fx / fy are along its X / Y. Split the hole face first if only part of it
    should carry the load."""
    b, err = _add_out(s, "AddBearingLoad", ((9, 1), (12, 1)), _ref(s.doc, csys) if isinstance(csys, str) else _raw(csys), _ents(_lst(faces_)))
    if b is None or err:
        raise SwxError("AddBearingLoad failed: swsLoadsAndRestraintsManagerBearingLoadError_e=%s" % err)
    b = cwi(b, "ICWBearingLoad")
    b.BearingLoadBeginEdit()
    b.BearingLoadUnit = 0
    b.Direction = 0 if fx and not fy else (1 if fy and not fx else 0)
    b.XDirectionValue = abs(float(fx)); b.YDirectionValue = abs(float(fy))
    b.XDirectionReverse2 = fx < 0; b.YDirectionReverse2 = fy < 0
    b.DistributionType = 1 if parabolic else 0
    e = b.BearingLoadEndEdit()
    if e:
        raise SwxError("BearingLoadEndEdit failed: %s" % e)
    s.loads_known = False                        # direction lives in the csys: run() skips the equilibrium check
    return b


def pressure_nonuniform(s, faces_, value, csys, const=0.0, x=0.0, y=0.0, xy=0.0, xx=0.0, yy=0.0):
    """Non-uniform pressure: p(X, Y) = value [MPa] * (const + x*X + y*Y + xy*X*Y + xx*X^2 + yy*Y^2)
    with X, Y in METRES in the coordinate system `csys` (feature name/object). Hydrostatic
    pressure on a wall: value = rho*g*1e-6, y = -1 with the csys origin at the free surface and Y
    up. The equilibrium check of run() does not know this load (pass check=False or tol)."""
    ents = _lst(faces_)
    p, err = s.lbc.AddPressure(0, _ents(ents), None, 0)
    if p is None or err:
        raise SwxError("AddPressure failed: swsPressureError_e=%s" % err)
    p = cwi(p, "ICWPressure")
    p.PressureBeginEdit()
    p.Unit = 0; p.Value = float(value) * 1e6
    p.IncludeNonUniformDistribution2 = True
    p.SetCoordinateSystem(_ref(s.doc, csys) if isinstance(csys, str) else _raw(csys))
    p.SetNonUniformData(float(const), float(x), float(y), float(xy), float(xx), float(yy))
    e = p.PressureEndEdit()
    if e:
        raise SwxError("PressureEndEdit (non-uniform) failed: swsPressureEndEditError_e=%s" % e)
    s.loads_known = False
    return p


def distributed_mass(s, faces_, mass):
    """Distributed (non-structural) mass in kg spread over faces: adds inertia in frequency /
    buckling studies and weight under gravity / centrifugal loads, no stiffness."""
    d, err = _add_out(s, "AddDistributedMass", ((12, 1), (3, 1), (5, 1)), _ents(_lst(faces_)), 0, float(mass))
    if d is None or err:
        raise SwxError("AddDistributedMass failed: %s" % err)
    return cwi(d, "ICWDistributedMass")


# ---------------------------------------------------------------- connectors

def _add_out(s, name, argtypes, *args):
    """Call a ICWLoadsAndRestraintsManager.AddXxx whose [out] ErrorCode is declared without the
    'out' flag in cosworks.tlb (pin, spring, bolt, elastic support, bearing load, distributed
    mass): pywin32's generated wrapper then chokes on the (object, error) pair
    ("'tuple' object has no attribute 'InvokeTypes'"). Invoke by name with the flag corrected."""
    raw = s.lbc._oleobj_.raw
    r = raw.InvokeTypes(raw.GetIDsOfNames(name), 0, 1, (9, 0), tuple(argtypes) + ((16387, 2),), *(args + (0,)))
    return r if isinstance(r, tuple) else (r, 0)


def _end(obj, name, what):
    e = getattr(obj, name)()
    if e:
        raise SwxError("%s: %s returned %s" % (what, name, e))
    return obj


def pin(s, faces1, faces2, retaining_ring=True, key=True, axial_k=0.0, rotational_k=0.0):
    """Pin connector between coaxial cylindrical faces of two bodies. retaining_ring = no relative
    axial translation, key = no relative rotation (False, False = both free; then axial_k [N/m]
    and rotational_k [N*m/rad] act as springs). Forces: connector_forces(s, name)."""
    c, err = _add_out(s, "AddPinConnector", ((12, 1), (12, 1)), _ents(_lst(faces1)), _ents(_lst(faces2)))
    if c is None or err:
        raise SwxError("AddPinConnector failed: swsPinConnectorError_e=%s" % err)
    c = cwi(c, "ICWPinConnector")
    c.PinConnectorBeginEdit()
    c.Unit = 0
    c.IncludeTypeWithRetainerRing = bool(retaining_ring); c.IncludeTypeWithKey = bool(key)
    if not retaining_ring:
        c.AxialStiffnessValue = float(axial_k)
    if not key:
        c.RotationalStiffnessValue = float(rotational_k)
    return _end(c, "PinConnectorEndEdit", "pin")


def spring(s, ents1, ents2, k_normal=0.0, k_shear=0.0, kind="flat", total=True, preload=0.0):
    """Spring connector. kind 'flat' (parallel planar faces), 'concentric' (cylindrical faces) or
    'points' (two vertices: k_normal is the axial stiffness). Stiffness in N/m when total=True, in
    (N/m)/m^2 when distributed. preload in N (compression positive)."""
    sub = {"flat": 0, "concentric": 1, "points": 2}[kind]
    c, err = _add_out(s, "AddSpringConnector", ((3, 1), (12, 1), (12, 1)), sub, _ents(_lst(ents1)), _ents(_lst(ents2)))
    if c is None or err:
        raise SwxError("AddSpringConnector failed: swsSpringConnectorError_e=%s" % err)
    c = cwi(c, "ICWSpringConnector")
    c.SpringConnectorBeginEdit()
    c.Unit = 0
    if sub != 2:
        c.StiffnessType = 0 if total else 1          # MEASURED: 0 = total, 1 = distributed (the reverse of swsStiffnessType_e's names)
        c.TangentialOrShearStiffnessValue = float(k_shear)
    c.NormalRadialStiffnessValue = float(k_normal)
    if preload:
        c.PreLoadForceValue = float(preload)
    return _end(c, "SpringConnectorEndEdit", "spring")


def rigid_connector(s, faces1, faces2):
    """Rigid connector: the two groups of faces (different bodies) keep their relative position."""
    c, err = s.lbc.AddRigidConnector(_ents(_lst(faces1)), _ents(_lst(faces2)), 0)
    if c is None or err:
        raise SwxError("AddRigidConnector failed: swsRigidConnectorError_e=%s" % err)
    return cwi(c, "ICWRigidConnector")


def elastic_support(s, faces_, k_normal, k_shear=0.0, total=False):
    """Elastic support fixture (spring foundation) on faces: stiffness in (N/m)/m^2 (distributed)
    or N/m (total=True)."""
    c, err = _add_out(s, "AddElasticConnector", ((12, 1),), _ents(_lst(faces_)))
    if c is None or err:
        raise SwxError("AddElasticConnector failed: swsElasticConnectorError_e=%s" % err)
    c = cwi(c, "ICWElasticConnector")
    c.ElasticConnectorBeginEdit()
    c.Unit = 0; c.StiffnessType = 1 if total else 0          # MEASURED: here 1 = total (the spring connector is the other way round)
    c.NormalStiffnessValue = float(k_normal); c.ShearStiffnessValue = float(k_shear)
    return _end(c, "ElasticConnectorEndEdit", "elastic support")


def bolt(s, head_edge, nut_edge, head_d, shank_d, preload=0.0, torque=None, material="Alloy Steel", tight_fit=False, kind=0):
    """Bolt connector (standard with nut by default): head_edge / nut_edge = the circular EDGES of
    the hole on the head side and on the nut side; head_d (= nut diameter) and shank_d in mm;
    preload = axial force in N (or torque= N*m with friction factor 0.2); material = a library
    name. Needs a no-penetration contact between the clamped parts to carry the preload.
    MEASURED LIMIT: on a multibody PART the connector is created and its values read back, but the
    solver stops with "Source surface not defined at Bolt connector" - not verified end to end;
    use it on assemblies only and check connector_forces(s, name)['axial'] against the preload."""
    c, err = _add_out(s, "AddBoltConnector", ((3, 1), (12, 1), (12, 1)), int(kind), _ents(_lst(head_edge)), _ents(_lst(nut_edge)))
    if c is None or err:
        raise SwxError("AddBoltConnector failed: swsBoltConnectorError_e=%s" % err)
    c = cwi(c, "ICWBoltConnector")
    c.BoltConnectorBeginEdit()
    c.HeadDiameterValue = float(head_d); c.NutDiameterValue = float(head_d)      # mm (the connector's default unit)
    c.BoltShankDiameterValue = float(shank_d)
    c.IncludeTightFit = bool(tight_fit)
    c.SetLibraryMaterial("solidworks materials", material)
    if torque is not None:
        c.PreLoadForceType = 1; c.PreLoadForceValue = float(torque); c.FrictionValue = 0.2
    else:
        c.PreLoadForceType = 0; c.PreLoadForceValue = float(preload)
    return _end(c, "BoltConnectorEndEdit", "bolt")


def bearing_connector(s, shaft_face, housing_face):
    """Bearing connector between a shaft's cylindrical face and the housing's cylindrical face
    (default: rigid, self-aligning off)."""
    c, err = s.lbc.AddBearingConnector(_raw(shaft_face), _raw(housing_face), 0)
    if c is None or err:
        raise SwxError("AddBearingConnector failed: %s" % err)
    return cwi(c, "ICWBearingConnector")


def connector_forces(s, name, step=1):
    """Forces carried by a pin / bolt / spring / bearing connector (N, N*m), by its tree name
    ('Pin Connector-1'; names from study_loads(s)): {'shear': (x, y, z, resultant), 'axial': ...,
    'bending': ..., 'torque': ...}."""
    a, err = s.results.GetConnectorForces2(int(step), name, 0, 0)
    if err or not a:
        raise SwxError("GetConnectorForces2(%r) failed: swsResultsError_e=%s" % (name, err))
    a = [float(x) for x in a]
    return {"shear": tuple(a[0:4]), "axial": tuple(a[4:8]), "bending": tuple(a[8:12]), "torque": tuple(a[12:16])}


def friction(c, mu):
    """Give a no-penetration contact set (from contact_set(..., 'contact')) a friction coefficient."""
    c.ContactSetBeginEdit()
    c.IncludeFriction2 = mu is not None and mu > 0
    if mu:
        c.FrictionValue = float(mu)
    e = c.ContactSetEndEdit()
    if e:
        raise SwxError("ContactSetEndEdit failed: %s" % e)
    return c


# ---------------------------------------------------------------- beams (see simulation.md: API limits)

def _has_beams(s):
    try:
        return cwi(s.cw.BeamManager, "ICWBeamManager").BeamCount > 0
    except Exception:
        return False


def beams(s):
    """Bodies treated as beams in the study: [{'index', 'type': 'beam' | 'truss', 'end1', 'end2'
    ('rigid' | 'hinge' | 'slide' | 'manual'), 'obj'}]. Structural members of a weldment are beams
    automatically in a new study; other solid bodies need to_beam(s, body)."""
    bm = cwi(s.cw.BeamManager, "ICWBeamManager")
    out = []
    conn = {0: "rigid", 1: "hinge", 2: "slide", 3: "manual"}
    for i in range(bm.BeamCount):
        b, e = bm.GetBeamBodyAt(i, 0)
        b = cwi(b, "ICWBeamBody")
        out.append({"index": i, "type": "truss" if b.BeamType == 1 else "beam",
                    "end1": conn.get(b.BeamEnd1ConnectionType), "end2": conn.get(b.BeamEnd2ConnectionType), "obj": b})
    return out


def to_beam(s, body=0):
    """Treat a solid body (an extrusion of constant section) as a beam; the study becomes a beam /
    mixed mesh study."""
    b = _pick_bodies(s, [body] if not isinstance(body, (list, tuple)) else body)
    for x in b:
        e = x["obj"].ConvertToBeamBody()
        if e:
            raise SwxError("ConvertToBeamBody failed: %s" % e)
    return beams(s)


def beam_define(s, which=None, truss=None, E=None, nu=None, density=None, yield_strength=None, end1=None, end2=None,
                shear=None, torsion=None):
    """Set beam / truss type, end connections ('rigid' | 'hinge' | 'slide') and a custom material
    on the beams (which = indices, default all). shear = shear factor of both directions (1 = whole area),
    torsion = torsional constant in mm^4. EVERY material call resets both without a word, also material_custom() without
    bodies=, which takes the beams along: give them here, in the last call before the mesh."""
    conn = {"rigid": 0, "hinge": 1, "slide": 2}
    for b in beams(s):
        if which is not None and b["index"] not in _lst(which):
            continue
        o = b["obj"]
        o.BeamBeginEdit()
        if truss is not None:
            o.BeamType = 1 if truss else 0
        if end1:
            o.BeamEnd1ConnectionType = conn[end1]
        if end2:
            o.BeamEnd2ConnectionType = conn[end2]
        e = o.BeamEndEdit()
        if e:
            raise SwxError("BeamEndEdit failed: %s" % e)
        if E is not None:
            m = cwi(o.GetDefaultMaterial(), "ICWMaterial")
            _fill_material(m, E, nu, density, yield_strength)
            e = o.SetBeamBodyMaterial(_raw(m))
            if e:
                raise SwxError("SetBeamBodyMaterial failed: %s" % e)
        if shear is not None or torsion is not None:
            o.BeamBeginEdit()
            if shear is not None:
                o.BeamShearY = o.BeamShearZ = float(shear)
            if torsion is not None:
                o.BeamTorsionalConstant = torsion * 1e-12                 # m^4
            e = o.BeamEndEdit()
            if e:
                raise SwxError("BeamEndEdit failed: %s" % e)
    return beams(s)


def beam_joints(s):
    """(Re)calculate the joints of all beams (needed after to_beam / geometry changes)."""
    bm = cwi(s.cw.BeamManager, "ICWBeamManager")
    j, e = bm.GetJointGroup(0)
    j = cwi(j, "ICWJoints")
    j.JointsBeginEdit(); j.IncludeAllSelectedBeam = True; j.CalculateJoints()
    e = j.JointsEndEdit()
    if e:
        raise SwxError("JointsEndEdit failed: %s" % e)
    return True


def _beam_sel(s, body_name):
    s.doc.ClearSelection2(True)
    if not s.doc.Extension.SelectByID2(body_name, "SOLIDBODY", 0, 0, 0, False, 0, None, 0):
        raise SwxError("no solid body named %r (names: [b.Name for b in bodies(doc)])" % body_name)
    o = s.doc.SelectionManager.GetSelectedObject6(1, -1)
    return o


def beam_load(s, body_name, vector=(0, 0, 0), moment=(0, 0, 0), per_length=False, ref="Front Plane"):
    """Force (N) / moment (N*m) on a WHOLE BEAM, total (spread uniformly) or per metre of length
    (per_length=True); components along the reference plane's directions (Front Plane: X, Y, Z
    like force()). body_name = the SOLIDWORKS body name ('Structural Member1[2]'). A concentrated end load:
    force() / remote_load() on the far face of a block made with beam_end_block()."""
    b = _beam_sel(s, body_name)
    v, m = [float(x) for x in vector], [float(x) for x in moment]
    if not any(v) and not any(m):
        raise SwxError("zero load")
    code = sum(1 << i for i, x in enumerate(v + m) if x)
    f, err = s.lbc.AddForce3(0, 2, 2, 0, 0, 0, [0.0], [0.0], False, False, 0, 0, code, 0.0, [abs(x) or 1.0 for x in v + m],
                             False, False, [_raw(b)], _ref(s.doc, ref), bool(per_length), 0)
    if f is None or err:
        raise SwxError("AddForce3 on a beam failed: swsForceError_e=%s" % err)
    f = cwi(f, "ICWForce")
    # AddForce3 stores 1 N (1 N.m) whatever Comps says: the values only arrive through the edit
    f.ForceBeginEdit()
    f.Unit = 0
    f.SetForceComponentValues2(*([bool(x) for x in v] + v))
    f.SetMomentComponentValues2(*([bool(x) for x in m] + m))
    e = f.ForceEndEdit()
    if e:
        raise SwxError("ForceEndEdit on a beam failed: swsForceEndEditError_e=%s" % e)
    got = list(f.GetForceComponentValues2(0, 0, 0, 0.0, 0.0, 0.0)[-3:]) + list(f.GetMomentComponentValues2(0, 0, 0, 0.0, 0.0, 0.0)[-3:])
    if any(x and abs(g - x) > 1e-6 * abs(x) for g, x in zip(got, v + m)):
        raise SwxError("beam load read back as %s, wanted %s" % (got, v + m))
    if per_length:
        s.loads_known = False                    # total = value x beam length, not tracked
    else:
        x = [q for q in bodies(s.doc) if q.Name == body_name]
        at = [c * 1e3 for c in x[0].GetMassProperties(1.0)[0:3]] if x else None
        _record(s, "beam load", body_name, F=v, M=m, at=at)
    return f


def beam_end_block(doc, end_face, size=None, depth=None):
    """Solid block (separate body) on the end face of a bar that will be a beam -> {'body', 'point', 'normal'}. Make it
    BEFORE the study: joints take no fixtures or loads by program, but the beam end bonds to a solid it touches
    (default global bonding). size = side (default 3 x the section), depth default = half of it. One block per end; use
    new_study(solver=1). Then beam_end_fix(s, block), or force() / remote_load() on its far face (beam_end_face)."""
    f = end_face                                        # a face dict of faces() / find_faces()
    n, c = f["normal"], [(f["box"][0][i] + f["box"][1][i]) / 2 for i in range(3)]
    size = float(size or 3 * max(f["box"][1][i] - f["box"][0][i] for i in range(3)))
    depth = float(depth or size / 2)
    sk = Sketch(doc, f["obj"])
    x, y = sk.to_sketch(*c)
    sk.rect(x - size / 2, y - size / 2, x + size / 2, y + size / 2)
    name, old = sk.close(), {b.Name for b in bodies(doc)}
    want = [c[i] + n[i] * depth for i in range(3)]
    for rev in (False, True):
        ft = extrude(doc, name, depth, reverse=rev, merge=False)
        b = [q for q in bodies(doc) if q.Name not in old][0]
        bb = b.GetBodyBox()
        if all(bb[i] * 1e3 - 1e-3 <= want[i] <= bb[i + 3] * 1e3 + 1e-3 for i in range(3)):
            return {"body": b.Name, "point": tuple(want), "normal": tuple(n)}
        select(doc, ft.Name, "BODYFEATURE")
        doc.EditDelete()
    raise SwxError("could not build the end block outwards")


def beam_end_face(s, block):
    """The face of the block away from the beam (face dict)."""
    p, n = block["point"], block["normal"]
    r = [f for f in faces(s.doc) if f["type"] == "plane" and near(f["normal"], n, 1e-6)
         and abs(sum((f["point"][i] - p[i]) * n[i] for i in range(3))) < 1e-3
         and all(f["box"][0][i] - 1e-3 <= p[i] <= f["box"][1][i] + 1e-3 for i in range(3))]
    if len(r) != 1:
        raise SwxError("far face of the block not found")
    return r[0]


def beam_end_stiff(s, block, E=2e6, nu=0.3):
    """Make the block nearly rigid (10 x steel, no mass; 100 x steel gave garbage results): with the beam's own material
    its local give adds about 2 % of deflection."""
    return material_custom(s, E, nu, 1e-3, 1e6, name="rigid block", bodies=["(%s)" % block["body"]])


def beam_end_fix(s, block):
    """Fix a beam end through its block: stiff material + fixed far face. Reaction: reactions(s, beam_end_face(s, block))."""
    beam_end_stiff(s, block)
    return fix(s, beam_end_face(s, block))


def beam_mesh(s, size=50.0):
    """Beam mesh. CreateMesh(0, 0, 0) - the 'default size' call used for solids - FAILS on a beam
    study (error 5); any non-zero size works (the size does not matter for straight beams)."""
    e = s.cw.CreateMesh(0, float(size), float(size) / 20)
    if e:
        raise SwxError("beam CreateMesh failed: %s" % e)
    s._c.clear()
    return mesh_info(s)


BEAM_FORCE = {"axial": 0, "shear1": 1, "shear2": 2, "moment1": 3, "moment2": 4, "torque": 5}
BEAM_STRESS = {"axial": 0, "bending1": 1, "bending2": 2, "torsional": 3, "worst": 4}


def beam_forces(s, body_name, comp="axial", step=1):
    """Beam element end forces (N, N*m) as [(element, end1, end2), ...]. comp: axial | shear1 |
    shear2 | moment1 | moment2 | torque (directions 1, 2 = the section's local axes). MEASURED
    LIMIT: on this install the call returns the elements of ONE beam of the study (which one varies) whatever
    body is selected - reliable only for single-beam studies or for the reactions at the first
    beam's end; cross-check with hand statics."""
    a, err = s.results.GetBeamForcesForEntities(BEAM_FORCE[comp], int(step), [_raw(_beam_sel(s, body_name))], 0, 0)
    if err:
        raise SwxError("GetBeamForcesForEntities failed: swsResultsError_e=%s" % err)
    a = list(a or ())
    return [(int(a[i]), float(a[i + 1]), float(a[i + 2])) for i in range(0, len(a), 3)]


def beam_stress_minmax(s, comp="axial", step=1):
    """Extreme beam stress over the whole study in MPa: {'min': (element, value), 'max': ...}.
    comp: axial | bending1 | bending2 | torsional. ('worst' = upper bound axial + bending is refused
    by the min/max call here, error 5: add |axial| + |bending1| + |bending2| yourself.)"""
    a, err = s.results.GetBeamMinMaxStress(BEAM_STRESS[comp], int(step), 0, 0)
    if err or not a:
        raise SwxError("GetBeamMinMaxStress failed: swsResultsError_e=%s" % err)
    return {"min": (int(a[0]), a[1] / 1e6), "max": (int(a[2]), a[3] / 1e6)}
