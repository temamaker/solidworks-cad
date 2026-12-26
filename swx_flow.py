"""swx_flow - SOLIDWORKS Flow Simulation (CFD add-in) helpers. See modules/flow.md.

Units: the Flow API is SI throughout (m, m/s, Pa, K, kg/s, m^3/s, N, W). These helpers keep SI for
every physical value; only face picking uses the swx convention (mm) because it goes through swx.
Verified on SOLIDWORKS Flow Simulation 2025 SP5 (licensed, not demo).
Imports from swx; swx never imports this file.

Two COM layers are used, both by plain late binding (their dispids are correct):
  NIK  - NIKCommonApi2 (documented in lang\\english\\CFWAPI.chm): BaseApiObject -> InteractiveApplication
         -> ModelDoc -> FDAProject -> features / parameters / solve / results.
  FW   - the add-in's own object FloWorks.App.GetAPI() (floworks.tlb, undocumented): IAppApi -> IDocumentApi
         -> IProjectApiHandler (computational domain, goal convergence data).
"""
import os, re, time, shutil, threading, subprocess
import pythoncom
import win32com.client as wc
from swx import *

FLOW_DIR = r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS Flow Simulation"
FLOW_BIN = os.path.join(FLOW_DIR, "binCFW")
FLOW_PROGID = "FloWorks.App"
SW_EXE = r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\SLDWORKS.exe"
FLOW_DOCS = os.path.join(FLOW_DIR, r"lang\english\Docs")
NIK_TLB = r"C:\Windows\system32\nikcommonapi2.dll"
TEMPLATE_INTERNAL_WATER = r"C:\ProgramData\COSMOS Applications\Flow Simulation 2025\template\internal_water.fwp"
_STARTUP_KEY = r"Software\SolidWorks\AddInsStartup\{D08D09B9-5944-48DF-9269-936C312A2FEE}"   # Flow Simulation 2025

MIN_FREE_GB = 1.2          # solve() refuses below this (a full disk crashes SOLIDWORKS)

# ---------------------------------------------------------------- enums (read from the type library)
_E = None


def flow_enums():
    """{enum name: {member: value}} of NIKCommonApi2 (nikParametersTypes_e, nikGoalParameters_e,
    nikBoundaryConditionTypes_e, FWVisualizationParametersMarkers, FWUnitsEnum ...)."""
    global _E
    if _E is None:
        if not os.path.exists(NIK_TLB):
            raise SwxError("Flow Simulation API is not installed (%s missing)" % NIK_TLB)
        tlb = pythoncom.LoadTypeLib(NIK_TLB)
        _E = {}
        for i in range(tlb.GetTypeInfoCount()):
            ti = tlb.GetTypeInfo(i)
            a = ti.GetTypeAttr()
            if a.typekind == pythoncom.TKIND_ENUM:
                _E[tlb.GetDocumentation(i)[0]] = {ti.GetNames(ti.GetVarDesc(j).memid)[0]: ti.GetVarDesc(j).value
                                                  for j in range(a.cVars)}
    return _E


def _ev(enum, key, prefix=""):
    """Value of an enum member given its number, its full name or its name without the prefix."""
    if isinstance(key, int):
        return key
    e = flow_enums()[enum]
    for k in (key, prefix + key):
        if k in e:
            return e[k]
    low = {k.lower(): v for k, v in e.items()}
    for k in (key.lower(), (prefix + key).lower()):
        if k in low:
            return low[k]
    raise SwxError("%r is not in %s; e.g. %s" % (key, enum, ", ".join(list(e)[:12])))


def _en(enum, value, prefix=""):
    for k, v in flow_enums()[enum].items():
        if v == value:
            return k[len(prefix):] if prefix and k.startswith(prefix) else k
    return str(value)


def PT(name):      # parameter type   PT("Velocity") -> 19
    return _ev("nikParametersTypes_e", name, "nik")


def BC(name):      # boundary condition type   BC("InletVelocity") -> 2
    return _ev("nikBoundaryConditionTypes_e", name, "nikBoundaryConditionType_")


def GP(name):      # goal parameter   GP("StaticPressure") -> 3
    e = flow_enums()["nikGoalParameters_e"]
    if isinstance(name, int):
        return name
    for k in (name, "nikGoalParameter_" + name, "nikGoalParameter_" + name + "Goal"):
        if k in e:
            return e[k]
    raise SwxError("%r is not a goal parameter; see flow_enums()['nikGoalParameters_e']" % name)


def MK(name):      # visualization parameter marker   MK("Pressure") -> 0
    return _ev("FWVisualizationParametersMarkers", name, "fwFPAR_")


GOAL_CALC = dict(min=0, max=1, av=2, average=2, bulk=3, bulk_av=3)      # nikGoalValueCalculateTypes_e
FEATURE_TYPES = {"bc": 2, "surface_source": 3, "volume_source": 4, "rotating_region": 5, "solid_material": 8,
                 "fluid_subdomain": 11, "surface_goal": 12, "volume_goal": 13, "local_mesh": 14,
                 "contact_resistance": 15}


# ---------------------------------------------------------------- start-up flag, disk
def flow_startup(value=None):
    """Read (value=None) or write the 'load at start-up' flag of the Flow Simulation add-in (0 / 1;
    None if absent). flow_start() (RunProduct2) sets it to 1 and SOLIDWORKS keeps it at 1 on exit:
    read it before flow_start() and write it back AFTER quit_sw()."""
    import winreg
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _STARTUP_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE)
    except OSError:
        if value is None:
            return None
        raise SwxError("add-in start-up key not found: " + _STARTUP_KEY)
    if value is not None:
        if sw_process() is not None:
            raise SwxError("write the start-up flag after quit_sw(): SOLIDWORKS overwrites it on exit")
        winreg.SetValueEx(k, None, 0, winreg.REG_DWORD, int(value))
    return winreg.QueryValueEx(k, None)[0]


def free_gb(path="C:\\"):
    return shutil.disk_usage(path).free / 1e9


def folder_mb(d):
    return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(d) for f in fs) / 1e6 if os.path.isdir(d) else 0.0


# ---------------------------------------------------------------- session
class Flow:
    """Session handles: sw (ISldWorks), base (NIK BaseApiObject), ia (NIK InteractiveApplication),
    api (FW IAppApi)."""
    def __init__(self, sw, base, ia, api):
        self.sw, self.base, self.ia, self.api = sw, base, ia, api


_F = None


def flow_start():
    """Start or attach to SOLIDWORKS WITH Flow Simulation loaded -> Flow.

    - SOLIDWORKS not running: started through the Flow API (BaseApiObject.RunProduct2), which loads
      the add-in during start-up (and sets its start-up flag to 1 - see flow_startup()).
    - SOLIDWORKS running with the add-in: attaches.
    - SOLIDWORKS running WITHOUT the add-in: raises. ISldWorks.LoadAddIn(FW03.dll) into a running
      session crashed inside FW03.dll (access violation) on this installation; quit_sw() first.
    Raises SwxError when the add-in runs as a demo version (no licence)."""
    global _F
    base = wc.Dispatch("NIKCommonApi2.BaseApiObject")
    if not base.LoadProductAPI2("Flow Simulation", "2025"):
        raise SwxError("Flow Simulation API did not load (LoadProductAPI2 returned False)")
    p = sw_process()
    if p is None:
        ia = base.RunProduct2(SW_EXE, FLOW_BIN)
        if ia is None:
            raise SwxError("RunProduct2 did not start SOLIDWORKS with Flow Simulation")
        sw = connect()
        d = new_part()
        close(d)
    else:
        sw = connect()
        if sw.GetAddInObject(FLOW_PROGID) is None:
            raise SwxError("SOLIDWORKS is running without the Flow Simulation add-in: quit_sw() and call "
                           "flow_start() again (LoadAddIn into a running session crashes FW03.dll)")
        ia = base.Attach2RunningObject2(sw_process()[0]) or base.Attach2RunningObject()
        if ia is None:
            raise SwxError("could not attach the Flow API to the running SOLIDWORKS")
    api = wc.dynamic.Dispatch(sw.GetAddInObject(FLOW_PROGID)).GetAPI()
    if ia.IsDemoVersion() or api.IsDemoVersion():
        raise SwxError("Flow Simulation runs as a demo version (no licence)")
    _F = Flow(sw, base, ia, api)
    return _F


def flow():
    return _F or flow_start()


# ---------------------------------------------------------------- dialogs
_DLG_TITLES = ("Flow Simulation", "Confirm Delete")


def flow_dialogs():
    """[(hwnd, title, [button texts])] of Flow Simulation message boxes open in SOLIDWORKS. They are
    task dialogs: their question text is not readable with sw_dialogs() (only the buttons are)."""
    import win32gui, win32process
    p = sw_process()
    out = []
    if not p:
        return out

    def each(h, _):
        if win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] == p[0] \
                and win32gui.GetClassName(h) == "#32770" and win32gui.GetWindowText(h).startswith(_DLG_TITLES):
            b = []
            win32gui.EnumChildWindows(h, lambda c, __: b.append((c, win32gui.GetWindowText(c)))
                                      if win32gui.GetClassName(c) == "Button" else True, None)
            out.append((h, win32gui.GetWindowText(h), b))
        return True

    win32gui.EnumWindows(each, None)
    return [(h, t, [x[1] for x in b]) for h, t, b in out] if not getattr(flow_dialogs, "_raw", False) else out


def click_flow_dialog(button="&No"):
    """Press a button (by its text, '&Yes' / '&No' / 'OK'; or a tuple of texts in order of preference)
    on every open Flow Simulation message box. Returns the number of boxes answered."""
    import win32gui
    flow_dialogs._raw = True
    try:
        raw = flow_dialogs()
    finally:
        flow_dialogs._raw = False
    n = 0
    want = [button] if isinstance(button, str) else list(button)
    for h, t, btns in raw:
        hit = None
        for w in want:
            for c, text in btns:
                if text.replace("&", "").lower() == w.replace("&", "").lower():
                    hit = c
                    break
            if hit:
                break
        if hit:
            win32gui.PostMessage(hit, 0x00F5, 0, 0)        # BM_CLICK
            n += 1
    return n


class dialog_guard:
    """`with dialog_guard("&No") as g:` - a background thread answers Flow Simulation message boxes
    while a blocking call runs (opening a model, activating or cloning a project). g.count = boxes
    answered. The usual box when a stored project is opened in a newer release or after a geometry
    change: "the model was modified. Do you want to reset mesh settings?" - "No" keeps the stored
    (often manual) mesh settings, "Yes" resets them to automatic."""
    def __init__(self, button="&No", period=1.0):
        self.button, self.period, self.count = button, period, 0
        self._stop = threading.Event()

    def _run(self):
        while not self._stop.wait(self.period):
            try:
                self.count += click_flow_dialog(self.button)
            except Exception:
                pass

    def __enter__(self):
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        return False


def flow_open(path, mesh_reset=False):
    """open_doc() for a model that holds Flow projects, answering the 'reset mesh settings?' box
    (mesh_reset=False -> "No"). Returns the IModelDoc2."""
    flow()
    with dialog_guard(("&Yes" if mesh_reset else "&No", "Cancel")):
        return open_doc(path)


# ---------------------------------------------------------------- projects
class Project:
    """One Flow Simulation project of the ACTIVE document: p (NIK FDAProject), h (FW IProjectApiHandler),
    md (NIK ModelDoc), name, folder (results folder, a numbered folder next to the model)."""
    def __init__(self, md, p):
        self.md, self.p = md, p
        self.h = flow().api.IActiveDoc.IActiveProject
        self.name = p.Name
        self.folder = p.ProjectFiles.ProjectDirectory

    def __repr__(self):
        return "<Flow project %r in %s>" % (self.name, self.folder)


def _md():
    md = flow().ia.ActiveDocument
    if md is None:
        raise SwxError("no active document for Flow Simulation (open a model first)")
    return md


def project_names():
    """Names of the Flow projects stored in the active document (empty list if none)."""
    return list(_md().GetProjectNames() or [])


def project(name=None, mesh_reset=False):
    """The active project, or activate project `name` (this switches the model configuration the
    project is attached to) -> Project. SOLIDWORKS objects of the document go stale on a switch."""
    md = _md()
    if name is None:
        p = md.GetActiveProject()
        if p is None:
            names = project_names()
            if not names:
                raise SwxError("the active document has no Flow Simulation project")
            name = names[0]
    if name is not None:
        if name not in project_names():
            raise SwxError("no project %r; projects: %s" % (name, project_names()))
        p = md.GetActiveProject()
        if p is None or p.Name != name:
            d = flow().api.IActiveDoc
            with dialog_guard(("&Yes" if mesh_reset else "&No", "Cancel")):
                for x in (d.Projects or []):
                    x = wc.dynamic.Dispatch(x)
                    if x.ProjectName == name:
                        d.ActivateProject(x, False)
                        break
            p = md.GetActiveProject()
        if p is None or p.Name != name:
            raise SwxError("could not activate project %r" % name)
    return Project(md, p)


def new_project(name, template=TEMPLATE_INTERNAL_WATER):
    """Create a project in the active document from a project template (.fwp) -> Project.
    The installed template is INTERNAL analysis, WATER, SI units, adiabatic walls, 293.2 K / 101325 Pa,
    laminar-and-turbulent, mesh level 3. The computational domain is reset to the model.
    There is no API for the wizard itself: another analysis type or fluid needs a template saved from
    the UI (Flow Simulation > Project > Create Template) or a model that already holds such a project
    (clone_project)."""
    if not os.path.exists(template):
        raise SwxError("template not found: " + template)
    md = _md()
    if name in project_names():
        raise SwxError("project %r already exists" % name)
    p = md.CreateProjectFromTemplate(template, name)
    if p is None:
        raise SwxError("CreateProjectFromTemplate returned nothing")
    pr = Project(md, p)
    rebuild_project(pr, reset_domain=True, reset_mesh=True)
    return pr


def clone_project(src, new_name, new_config=None, copy_results=False):
    """Clone project `src` (Project) as `new_name` -> Project (activated). With new_config the clone
    goes to a NEW model configuration of that name (so dimension changes do not touch the source);
    otherwise it shares the source's configuration."""
    md = src.md
    if new_config:
        r = md.CloneProjectToNewConfiguration(src.p, new_config, new_name, copy_results, None, None)
        p = r[-1] if isinstance(r, tuple) else None
    else:
        p = md.CloneProject(src.p, "", new_name, copy_results)
    if new_name not in project_names():
        raise SwxError("clone failed; projects: %s" % project_names())
    return project(new_name)


def delete_project(name):
    """Delete a project (not the active one: activate another first) and its results folder.
    The 'Confirm Delete' box is answered Yes."""
    d = flow().api.IActiveDoc
    for x in (d.Projects or []):
        x = wc.dynamic.Dispatch(x)
        if x.ProjectName == name:
            with dialog_guard("&Yes"):
                d.DeleteProject(x)
            break
    return name not in project_names()


def rebuild_project(pr, reset_domain=False, reset_mesh=False):
    """Rebuild the project (after geometry or settings changes). Raises with Flow's message on error."""
    ok = pr.md.Rebuild(reset_domain, reset_mesh, True, True, True)
    err = pr.p.GetLastRebuildError()
    if err:
        raise SwxError("Flow rebuild: " + err)
    return ok


def project_info(pr):
    """dict: name, folder, type ('internal'/'external'), fluids, heat_in_solids, gravity, radiation,
    domain (xmin, xmax, ymin, ymax, zmin, zmax in m), mesh_level."""
    h = pr.h
    fl = []
    for i in range(h.FluidSubstancesCount):
        r = h.GetSubstanceUUIDAndName(i)
        fl.append(r[-1])
    return dict(name=pr.name, folder=pr.folder, type={0: "external", 1: "internal"}.get(h.ProblemType, h.ProblemType),
                fluids=fl, heat_in_solids=bool(pr.p.EnableHeatTransferInSolids), gravity=bool(pr.p.EnableGravitation),
                radiation=bool(pr.p.EnableRadiation), domain=domain(pr), mesh_level=mesh_level(pr))


def domain(pr, **kw):
    """Computational domain in metres -> (xmin, xmax, ymin, ymax, zmin, zmax).
    domain(pr, xmin=..., zmax=...) sets the given sides (a 2D / symmetry cut is made in the UI: the
    boundary TYPE of a side has no API, only its position)."""
    h = pr.h
    names = ("Xmin", "Xmax", "Ymin", "Ymax", "Zmin", "Zmax")
    for k, v in kw.items():
        n = k[0].upper() + k[1:].lower()
        if n not in names:
            raise SwxError("domain side %r?" % k)
        setattr(h, "ComputationalDomain" + n, float(v))
    return tuple(getattr(h, "ComputationalDomain" + n) for n in names)


# ---------------------------------------------------------------- parameters
def _params(obj):
    """[(type number, IParameter)] of a NIK object that is (or converts to) a ParametrizedFeature."""
    try:
        x = obj.GetInterface("IParametrizedFeature")
    except Exception:
        x = obj
    if x is None:
        return []
    e = x.EnumParameters()
    out = []
    if e is None:
        return out
    e.Reset()
    while True:
        q = e.Next()
        if q is None:
            break
        out.append((q.Type, q))
    return out


def _pget(q):
    for getter in ("GetValue", "GetLongValue", "GetBoolValue", "GetStringValue"):
        try:
            err, v = getattr(q, getter)(0 if getter != "GetStringValue" else "")
        except Exception:
            continue
        if err == 0:
            return v
    return None


def _pset(q, v):
    if isinstance(v, bool):
        tries = ("SetBoolValue", "SetLongValue")
    elif isinstance(v, int):
        tries = ("SetLongValue", "SetValue")
    elif isinstance(v, str):
        tries = ("SetStringValue",)
    else:
        tries = ("SetValue",)
    err = None
    for s in tries:
        try:
            err = getattr(q, s)(v)
        except Exception as e:
            err = e
            continue
        if err == 0:
            return True
    raise SwxError("parameter %s rejected value %r (%r)" % (_en("nikParametersTypes_e", q.Type, "nik"), v, err))


def params(obj):
    """{parameter name: value} of a feature / mesh settings / initial conditions object
    (names are nikParametersTypes_e without 'nik': 'Velocity', 'StaticPressure', 'InitialMeshLevel' ...)."""
    return {_en("nikParametersTypes_e", t, "nik"): _pget(q) for t, q in _params(obj)}


def set_params(obj, **values):
    """Set parameters by name: set_params(feat, Velocity=0.05, Temperature=300). SI units."""
    ps = dict(_params(obj))
    for k, v in values.items():
        t = PT(k)
        if t not in ps:
            raise SwxError("object has no parameter %s; it has %s" % (k, sorted(params(obj))))
        _pset(ps[t], v)


def mesh_level(pr, level=None, gap=None):
    """Read or set the level of the automatic initial (global) mesh, 1..7 (and the minimum gap size, m).
    Changing it invalidates the mesh: solve(..., mesh=True)."""
    ms = pr.p.GlobalMeshSettings
    if level is not None:
        set_params(ms, InitialMeshLevel=int(level))
    if gap is not None:
        pr.h.CustomMinimalGapSize = True
        pr.h.MinimalGapSize = float(gap)
    return params(ms).get("InitialMeshLevel")


def initial_conditions(pr, **values):
    """Global initial / ambient conditions: read {name: value}, or set e.g. Temperature=, StaticPressure=,
    VelocityAlongXdirection= (the free-stream velocity of an EXTERNAL analysis)."""
    ic = pr.p.GlobalInitialConditions
    if values:
        set_params(ic, **values)
    return params(ic)


def calc_options(pr, max_iterations=None, max_travels=None, goals_convergence=None, refinement=None):
    """Finish conditions of the solver -> dict. max_iterations=N stops after N iterations (use it as a
    safety limit), max_travels=T, goals_convergence=True/False, refinement=False switches the
    'minimum refinement number' condition off."""
    c = pr.p.GetCalculationControlOptions()
    if max_iterations is not None:
        c.UseMaximumIterations = True
        c.MaximumIterations = int(max_iterations)
    if max_travels is not None:
        c.UseMaximumTravels = True
        c.UseManualMaximumTravels = True
        c.MaximumTravels = float(max_travels)
    if goals_convergence is not None:
        c.UseGoalsConvergence = bool(goals_convergence)
    if refinement is not None:
        c.UseMinimumRefinementNumber = bool(refinement)
    return dict(rule={0: "one", 1: "all"}.get(c.FinishConditionsRule), max_iterations=(c.UseMaximumIterations, c.MaximumIterations),
                max_travels=(c.UseMaximumTravels, c.MaximumTravels), goals_convergence=c.UseGoalsConvergence,
                refinement=(c.UseMinimumRefinementNumber, c.MinimumRefinementNumber))


# ---------------------------------------------------------------- features
def _feats(pr):
    e = pr.p.EnumFeatures()
    out = []
    if e is None:
        return out
    e.Reset()
    while True:
        f = e.Next()
        if f is None:
            break
        out.append(f)
    return out


def _refs(f):
    try:
        t = f.GetInterface("ITopologyBasedFeature")
        return list(t.GetReferencesNames() or []) if t is not None else []
    except Exception:
        return []


def features(pr):
    """[dict] of the project's API-visible features (boundary conditions, sources, surface / volume
    goals, local meshes, solid materials, fluid subdomains ...): name, type, kind (bc / goal ...),
    refs (reference names), and for a boundary condition `bc` (type name) plus its `params`; for a
    goal `goal` (parameter name) and `calc` (min / max / av / bulk).
    NOT listed (no API): global, point and equation goals, fans, porous media, heat sinks, result plots."""
    kinds = {v: k for k, v in FEATURE_TYPES.items()}
    out = []
    for f in _feats(pr):
        d = dict(name=f.Name, type=f.Type, kind=kinds.get(f.Type, str(f.Type)), refs=_refs(f), obj=f)
        if f.Type in (12, 13):
            try:
                g = f.GetInterface("IParameterGoal")
                d["goal"] = _en("nikGoalParameters_e", g.Parameter, "nikGoalParameter_")
                d["calc"] = {0: "min", 1: "max", 2: "av", 3: "bulk"}.get(g.ValueToCalculate, g.ValueToCalculate)
            except Exception:
                pass
        else:
            ps = params(f)
            if f.Type == 2 and ps.get("BoundaryConditionType") is not None:
                d["bc"] = _en("nikBoundaryConditionTypes_e", ps["BoundaryConditionType"], "nikBoundaryConditionType_")
            d["params"] = ps
        out.append(d)
    return out


def feature(pr, name):
    for f in _feats(pr):
        if f.Name == name:
            return f
    raise SwxError("no Flow feature %r; features: %s" % (name, [f.Name for f in _feats(pr)]))


def set_feature(pr, name, **values):
    """Change parameter values of an existing feature, e.g. set_feature(pr, "Inlet Velocity1", Velocity=0.02).
    Results become stale: solve again."""
    set_params(feature(pr, name), **values)


def delete_flow_feature(pr, name):
    return bool(feature(pr, name).Delete())


def _add(pr, ftype, faces=None, name=None, setup=None, ref=0, body=None, component=None):
    """Create a feature of nikFeaturesTypes_e `ftype`, run setup(f), reference the given face objects
    (selected in SOLIDWORKS, taken with UpdateReferenciesFromSelection) or a body / component name."""
    doc = cast(flow().sw.ActiveDoc, "IModelDoc2")
    f = pr.p.CreateTemporaryFeature(ftype)
    if f is None:
        raise SwxError("CreateTemporaryFeature(%s) returned nothing" % ftype)
    if setup:
        setup(f)
    t = f.GetInterface("ITopologyBasedFeature")
    if faces is not None:
        if not isinstance(faces, (list, tuple)):
            faces = [faces]
        clear(doc)
        for i, fc in enumerate(faces):
            select_obj(doc, fc["obj"] if isinstance(fc, dict) else fc, append=i > 0)
        n = t.UpdateReferenciesFromSelection(ref)
        clear(doc)
        if not n:
            n = len(t.GetReferencesNames() or [])
        if not n:
            raise SwxError("no reference was taken from the selection")
    if body is not None and not t.AddModelBody(0, body):
        raise SwxError("body %r not accepted" % body)
    if component is not None and not t.AddComponent(0, component):
        raise SwxError("component %r not accepted" % component)
    if name:
        f.SetName(name)
    if not pr.p.AddTemporaryFeature(f):
        raise SwxError("AddTemporaryFeature refused the feature (%s)" % (pr.p.GetLastRebuildError() or "no message"))
    return f


def add_bc(pr, kind, faces, name=None, **values):
    """Boundary condition on face objects (dicts from swx.faces() or IFace2).
    kind: 'InletVelocity', 'InletMassFlow', 'InletVolumetricFlow', 'OutletMassFlow', 'OutletVolumetricFlow',
    'OutletVelocity', 'StaticPressure', 'TotalPressure', 'EnvironmentPressure', 'RealWall', 'IdealWall'.
    values (SI): Velocity=, MassFlowRate=, VolumeFlowRate=, StaticPressure=, TotalPressure=,
    EnvironmentPressure=, Temperature=, WallTemperature= (set AdjustWallTemperature=True with it) ...
    The faces must touch the fluid (for an internal analysis: the INNER faces of the lids)."""
    def setup(f):
        set_params(f, BoundaryConditionType=BC(kind))
        if values:
            set_params(f, **values)
    return _add(pr, 2, faces, name, setup)


def add_surface_goal(pr, parameter, faces, calc="av", name=None):
    """Surface goal: parameter e.g. 'StaticPressure', 'TotalPressure', 'Velocity', 'MassFlow', 'VolumeFlow',
    'XForce', 'YForce', 'ZForce', 'NormalForce', 'ShearForce', 'Temperature', 'HeatTransferRate',
    'SolidTemperature' (see flow_enums()['nikGoalParameters_e']); calc 'av' / 'bulk' / 'min' / 'max'
    (ignored for integral quantities such as flow rates and forces). Goals must exist BEFORE solving."""
    def setup(f):
        g = f.GetInterface("IParameterGoal")
        e = g.SetParameter(GP(parameter))
        if e:
            raise SwxError("goal parameter %r rejected (%s)" % (parameter, e))
        g.SetValueToCalculate(GOAL_CALC[calc])
    return _add(pr, 12, faces, name, setup)


def add_volume_goal(pr, parameter, body=None, component=None, calc="av", name=None):
    """Volume goal on a body (part) or component (assembly) by name."""
    def setup(f):
        g = f.GetInterface("IParameterGoal")
        e = g.SetParameter(GP(parameter))
        if e:
            raise SwxError("goal parameter %r rejected (%s)" % (parameter, e))
        g.SetValueToCalculate(GOAL_CALC[calc])
    return _add(pr, 13, None, name, setup, body=body, component=component)


def _source_setup(type_param, by_value, values):
    """setup(f) for a heat source: sets the source TYPE that matches the value given (the type is a
    separate parameter - without it a flux / specific rate is stored but ignored by the solver)."""
    given = [k for k in by_value if k in values]
    if len(given) > 1:
        raise SwxError("give one of %s, not %s" % (sorted(by_value), given))

    def setup(f):
        if given and type_param not in values:
            set_params(f, **{type_param: by_value[given[0]]})
        if values:
            set_params(f, **values)
    return setup


def add_surface_source(pr, faces, name=None, **values):
    """Surface heat source on faces: HeatGenerationRate= (W, the TOTAL over all the faces given, spread
    over their wetted area) or SpecificSurfaceHeatGenerationRate= (W/m^2, acts on the wetted area only).
    The source type (SurfaceSourceType 0 = rate, 1 = flux) is set to match. Verified by the energy balance
    Q = m cp dT (bulk-average outlet temperature goal) for both kinds."""
    return _add(pr, 3, faces, name, _source_setup("SurfaceSourceType", {"HeatGenerationRate": 0,
                "SpecificSurfaceHeatGenerationRate": 1}, values))


def add_volume_source(pr, body=None, component=None, name=None, **values):
    """Volume heat source on a body / component: HeatGenerationRate= (W), SpecificVolumeHeatGenerationRate=
    (W/m^3) or Temperature= (K). The source type (VolumeSourceType 0 = temperature, 1 = rate, 2 = specific
    rate) is set to match."""
    return _add(pr, 4, None, name, _source_setup("VolumeSourceType", {"Temperature": 0, "HeatGenerationRate": 1,
                "SpecificVolumeHeatGenerationRate": 2}, values), body=body, component=component)


def add_local_mesh(pr, faces=None, body=None, component=None, name=None, **values):
    """Local mesh on faces or a body / component: FluidCellsRefinementLevel=, SolidCellsRefinementLevel=,
    FluidSolidBoundaryCellsRefinementLevel= (each 0..9, relative to the basic mesh)."""
    return _add(pr, 14, faces, name, (lambda f: set_params(f, **values)) if values else None, body=body, component=component)


# ---------------------------------------------------------------- solve
def _solver_pids():
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    except Exception:
        return set()
    pids = set()
    for line in out.splitlines():
        c = [x.strip('"') for x in line.split('","')]
        if len(c) > 1 and c[0].lower() in ("efdsolver.exe", "fwrun.exe"):
            pids.add(int(c[1]))
    return pids


def clean_results(pr_or_folder):
    """Delete the results of a project (mesh, fields, goal history). Returns MB freed.
    While the model is open SOLIDWORKS keeps two small files of the ACTIVE project locked
    (<n>.fbd, <n>.geom, about 0.1 MB): they stay; call clean_results(folder) again after closing
    the model to remove the folder itself. The project definition lives in the model file."""
    import gc
    d = pr_or_folder.folder if isinstance(pr_or_folder, Project) else pr_or_folder
    mb = folder_mb(d)
    _RH.clear()
    gc.collect()
    if os.path.isdir(d):
        if isinstance(pr_or_folder, Project):
            try:
                pr_or_folder.h.GetPostDocAPI().UnloadRes()
            except Exception:
                pass
        shutil.rmtree(d, ignore_errors=True)
    return mb - folder_mb(d)


def solve(pr, mesh=True, new=True, timeout=900, log=print, min_free_gb=None):
    """Mesh (mesh=True) and solve the project, blocking -> dict(ok, seconds, cells, iterations, result_mb,
    free_gb, folder). new=True starts a new calculation, False continues the stored one.
    - Refuses when the disk has less than MIN_FREE_GB free (results go next to the model).
    - timeout (s): a watchdog ends the solver processes THIS solve started; the call then returns ok=False.
    - The solver monitor window is closed automatically. Calls from the same script must wait: the COM
      call returns only when the run is over."""
    need = MIN_FREE_GB if min_free_gb is None else min_free_gb
    fg = free_gb(pr.folder[:3])
    if fg < need:
        raise SwxError("only %.2f GB free on %s (< %.1f): clean results before solving" % (fg, pr.folder[:3], need))
    _RH.clear()
    before = _solver_pids()
    done = threading.Event()
    killed = []

    def watchdog():
        t0 = time.time()
        while not done.wait(5):
            if time.time() - t0 > timeout or free_gb(pr.folder[:3]) < 0.5:
                for pid in _solver_pids() - before:
                    subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
                    killed.append(pid)
                return

    th = threading.Thread(target=watchdog, daemon=True)
    th.start()
    t = time.time()
    try:
        ok = bool(pr.p.Solve(bool(mesh), bool(new), True))
    finally:
        done.set()
    dt = time.time() - t
    if not ok and dt < 3 and not killed:
        raise SwxError("Solve refused to start (%s). Usual cause: the project uses user-defined substances that are "
                       "missing from this machine's Engineering Database (the 'Add All / Cancel' box at opening was "
                       "cancelled), or a rebuild error." % (pr.p.GetLastRebuildError() or "no message"))
    info = dict(ok=ok and not killed, seconds=round(dt, 1), killed=killed, folder=pr.folder, cells=None, iterations=None)
    try:
        e = pr.p.EnumFDAResultFiles()
        while e is not None:
            q = e.Next()
            if q is None:
                break
            if not os.path.basename(q.GetPathToFDAResultFile()).startswith("r_"):
                info["cells"], info["iterations"] = q.GetMeshCellsCount(), q.GetIterationsNumber()
    except Exception:
        pass
    info["result_mb"] = round(folder_mb(pr.folder), 1)
    info["free_gb"] = round(free_gb(pr.folder[:3]), 2)
    if log:
        log("solve %s: %s" % (pr.name, {k: v for k, v in info.items() if k != "folder"}))
    return info


def mesh_only(pr):
    """Build the mesh without solving -> True/False."""
    return bool(pr.p.CreateMesh2(True, False))


# ---------------------------------------------------------------- results
def _post(pr):
    h = pr.h.GetPostDocAPI()
    if h is None:
        raise SwxError("project has no results interface")
    h.LoadLastResults()
    return h


def goals(pr, service=False):
    """{goal name: dict(value, av, min, max, delta, criteria, progress, converged, unit, history)} after
    a solve. value = last iteration; av / min / max / delta are over the goal's analysis interval (what
    the Goals dialog shows as Averaged Value / Minimum / Maximum / Delta); converged = delta <= criteria.
    ALL goals stored in the project are returned, including global, point and equation goals made in
    the UI. Values are SI whatever the project's unit system."""
    g = _post(pr).GetGoals()
    out = {}
    for i in range(g.GetGoalsCount()):
        q = g.GetGoalByIndex(i)
        if q is None or (q.IsServiceGoal() and not service):
            continue
        man, crit = q.GetCriteria(False, 0.0)
        hist, okh = q.GetValues(None, False)
        d = dict(value=q.GetValue(), av=q.GetAvValue(), min=q.GetMinValue(), max=q.GetMaxValue(), delta=q.GetDelta(),
                 criteria=crit, progress=q.GetProgress(), unit=_en("FWUnitsEnum", q.GetUnit(), "fwIDR_"),
                 in_convergence=bool(q.GetUseInConvergence()), history=list(hist or []))
        d["converged"] = d["delta"] <= d["criteria"] if d["criteria"] else None
        out[q.GetGoalName()] = d
    return out


def goal(pr, name, key="value"):
    g = goals(pr, service=True)
    if name not in g:
        raise SwxError("no goal %r; goals: %s" % (name, list(g)))
    return g[name][key] if key else g[name]


def iterations(pr):
    """Iteration numbers at which goals were recorded (last = iterations done)."""
    g = _post(pr).GetGoals()
    it, ok = g.GetIterations(None, False)
    return list(it or [])


def field_minmax(pr, parameter):
    """(min, max, min_xyz, max_xyz) of a field parameter over the whole computational domain, SI.
    parameter: marker name or number - 'Pressure', 'Velocity', 'X_velocity', 'Temperature',
    'Temperature_fluid', 'Temperature_solid', 'Mach_Number', 'TotalPressure', 'Density' ...
    (flow_enums()['FWVisualizationParametersMarkers'])."""
    h = _post(pr)
    m = MK(parameter)
    lo, hi = h.GetParamMinMax(m, 0.0, 0.0)
    a = h.GetParamMinLocation(m, 0.0, 0.0, 0.0, 0)
    b = h.GetParamMaxLocation(m, 0.0, 0.0, 0.0, 0)
    return lo, hi, tuple(a[:3]), tuple(b[:3])


class _quiet:
    """Silence the result reader, which prints its log to the console of the calling process."""
    def __enter__(self):
        import sys
        try:
            sys.stdout.flush()
            self.fd = os.dup(1)
            self.nul = os.open(os.devnull, os.O_WRONLY)
            os.dup2(self.nul, 1)
        except Exception:
            self.fd = None
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            os.dup2(self.fd, 1)
            os.close(self.fd)
            os.close(self.nul)
        return False


_RH = {}


def _fld(pr):
    f = pr.p.ProjectFiles.FLDFile
    if not f or not os.path.exists(f):
        raise SwxError("project %r has no results on disk (%s): solve it first" % (pr.name, f))
    return f


def _handler(pr):
    """Result handler of the last result file, loaded into THIS process (BaseApiObject.LoadFDAResultFile).
    FDAProject.LoadResults() also returns a handler, but its point evaluator answers 0.0 for everything."""
    f = _fld(pr)
    key = (f, os.path.getmtime(f))
    if key not in _RH:
        _RH.clear()
        with _quiet():
            _RH[key] = flow().base.LoadFDAResultFile(f, False)
        if _RH[key] is None:
            raise SwxError("could not load " + f)
    return _RH[key]


def point_value(pr, parameter, x, y, z, interpolate=True):
    """Field value at a point (metres, model coordinates), SI. interpolate=False returns the value of
    the cell containing the point. None where the parameter is not defined (outside the domain)."""
    ev = _handler(pr).CreateParametersEvaluatorAtPoint(float(x), float(y), float(z), bool(interpolate))
    if ev is None:
        return None
    ok, v = ev.Evaluate(MK(parameter), 0.0)
    return v if ok else None


def line_values(pr, parameter, p0, p1, n=21, interpolate=True):
    """[(s, value)] at n points from p0 to p1 (metres); s = distance from p0."""
    rh = _handler(pr)
    m = MK(parameter)
    out = []
    L = sum((b - a) ** 2 for a, b in zip(p0, p1)) ** 0.5
    for i in range(n):
        t = i / (n - 1.0)
        pt = [a + (b - a) * t for a, b in zip(p0, p1)]
        ev = rh.CreateParametersEvaluatorAtPoint(pt[0], pt[1], pt[2], bool(interpolate))
        v = None
        if ev is not None:
            ok, v = ev.Evaluate(m, 0.0)
            if not ok:
                v = None
        out.append((t * L, v))
    return out


def result_files(pr):
    """[dict(path, cells, iterations, type, transient, physical_time)] of the result files on disk."""
    out = []
    e = pr.p.EnumFDAResultFiles()
    while e is not None:
        q = e.Next()
        if q is None:
            break
        out.append(dict(path=q.GetPathToFDAResultFile(), cells=q.GetMeshCellsCount(), iterations=q.GetIterationsNumber(),
                        type={1: "external", 2: "internal", 3: "external"}.get(q.GetFDAProblemType()),
                        transient=bool(q.IsTransientAnalysis()), physical_time=q.GetPhysicalAnalysisTime()))
    return out


def export_stored_plots(pr):
    """Run Batch Results Processing: every result feature stored in the project that has an export
    (XY plots, surface / volume / point parameters, goal plots) is written as .xls / .xlsx into the
    results folder. Returns the list of files. Read them with read_xls()."""
    before = set(os.listdir(pr.folder))
    pr.p.RunBRP2()
    return sorted(f for f in os.listdir(pr.folder) if f.lower().endswith((".xls", ".xlsx", ".txt", ".csv"))
                  and (f not in before or f.lower().endswith((".xls", ".xlsx"))))


def read_xls(path):
    """{sheet name: rows} of an exported .xls/.xlsx (needs xlrd / openpyxl; no Excel)."""
    out = {}
    if path.lower().endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True)
        for ws in wb.worksheets:
            out[ws.title] = [list(r) for r in ws.iter_rows(values_only=True)]
    else:
        import xlrd
        wb = xlrd.open_workbook(path)
        for sh in wb.sheets():
            out[sh.name] = [sh.row_values(i) for i in range(sh.nrows)]
    return out
