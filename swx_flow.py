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
import swx
from swx import *

FLOW_DIR = r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS Flow Simulation"
FLOW_BIN = os.path.join(FLOW_DIR, "binCFW")
FLOW_PROGID = "FloWorks.App"
SW_EXE = r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\SLDWORKS.exe"
FLOW_DOCS = os.path.join(FLOW_DIR, r"lang\english\Docs")
NIK_TLB = r"C:\Windows\system32\nikcommonapi2.dll"
TEMPLATE_INTERNAL_WATER = r"C:\ProgramData\COSMOS Applications\Flow Simulation 2025\template\internal_water.fwp"
_ROT_TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "flow_rotating.fwp")
_SYM_TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "flow_symmetry.fwp")
_SYM_BYTE = 11541                                       # bit mask, in the order of _SIDES
_SIDES = ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")
_ROT_AXIS_BYTE = 0x2da1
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
    if _F is not None and sw_process() is not None:
        try:
            _F.sw.RevisionNumber()
            return _F                        # attaching twice from one process disconnects the first objects
        except Exception:
            pass
    _F = None
    base = wc.Dispatch("NIKCommonApi2.BaseApiObject")
    if not base.LoadProductAPI2("Flow Simulation", "2025"):
        raise SwxError("Flow Simulation API did not load (LoadProductAPI2 returned False)")
    p = sw_process()
    if p is None:
        import hidden_desktop
        stop = threading.Event()

        def boxes():                                    # a start-up message ("Toolbar information ...") blocks RunProduct2
            while not stop.wait(2):
                for title, texts, buttons in hidden_desktop.dialogs():
                    if len(buttons) == 1:
                        print("start-up message dismissed:", title, texts)
                        hidden_desktop.dialogs(buttons[0])
        w = threading.Thread(target=boxes, daemon=True)
        w.start()
        try:
            ia = base.RunProduct2(SW_EXE, FLOW_BIN)
            t0 = time.time()
            while ia is None and time.time() - t0 < 120:       # it gives up while SOLIDWORKS is still starting
                time.sleep(3)
                if sw_process() is not None:
                    try:
                        ia = base.Attach2RunningObject2(sw_process()[0])
                    except pythoncom.com_error:
                        ia = None
        finally:
            stop.set()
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


def new_project(name, template=TEMPLATE_INTERNAL_WATER, **settings):
    """Create a project in the active document -> Project, without the wizard and without any window.
    new_project("p") is an INTERNAL WATER project (the installed template: SI, adiabatic walls, 293.2 K /
    101325 Pa, laminar and turbulent, mesh level 3); every other kind is given with the keywords of
    project_settings():
        new_project("ext", analysis="external", fluid="Air", velocity=(10, 0, 0), domain_box=(...))
        new_project("cht", fluid="Air", conduction=True, solid="Aluminum")
        new_project("rot", fluid="Air", rotation="global", omega=100.0, axis="Z")   # axis: only at creation
        new_project("fan", fluid="Air", rotation="mixing")                          # local rotating regions
        new_project("half", analysis="external", fluid="Air", velocity=(10, 0, 0), domain_box=(...),
                    symmetry=("ymin",))     # symmetry planes of the domain: only at creation, external only;
                                            # put that side of domain_box ON the plane (forces are then of the half)
    An external project needs domain_box (or domain(pr, ...)): the reset domain is the model's own box."""
    sym = settings.pop("symmetry", None) or ()
    sym = tuple(x.lower() for x in ((sym,) if isinstance(sym, str) else sym))
    if sym:
        if settings.get("analysis") != "external" or settings.get("rotation") == "global" or set(sym) - set(_SIDES):
            raise SwxError("symmetry= takes sides out of %s, for analysis='external' without global rotation" % (_SIDES,))
        if settings.get("flow2d"):
            raise SwxError("flow2d resets the symmetry sides: leave it out and add its two sides, e.g. symmetry=('ymin', 'zmin', 'zmax')")
        import tempfile
        b = bytearray(open(_SYM_TEMPLATE, "rb").read())       # no API sets the boundary type of a domain side
        b[_SYM_BYTE] = sum(1 << _SIDES.index(x) for x in set(sym))
        template = os.path.join(tempfile.gettempdir(), "swx_flow_symmetry.fwp")
        open(template, "wb").write(b)
    axis = settings.pop("axis", None)
    if axis is not None and (settings.get("rotation") != "global" or axis.upper() not in ("X", "Y", "Z")):
        raise SwxError("axis= ('X', 'Y', 'Z') goes with rotation='global' only")
    if settings.get("rotation") == "global":
        import tempfile
        b = bytearray(open(_ROT_TEMPLATE, "rb").read())       # the axis has no API: it is one byte of the template
        b[_ROT_AXIS_BYTE] = "XYZ".index((axis or "Z").upper())
        template = os.path.join(tempfile.gettempdir(), "swx_flow_rotating.fwp")
        open(template, "wb").write(b)
    if not os.path.exists(template):
        raise SwxError("template not found: " + template)
    md = _md()
    if name in project_names():
        raise SwxError("project %r already exists" % name)
    p = md.CreateProjectFromTemplate(template, name)
    if p is None:
        raise SwxError("CreateProjectFromTemplate returned nothing")
    pr = Project(md, p)
    try:
        if settings.get("analysis") != "external":
            rebuild_project(pr, reset_domain=True, reset_mesh=True)
        else:
            md.Rebuild(True, True, True, True, True)      # may fail (a body without cavity as an internal project)
            settings = dict(settings)
            project_settings(pr, analysis=settings.pop("analysis"), fluid=settings.pop("fluid", None))
        if settings:
            project_settings(pr, **settings)
        if settings.get("rotation") == "global":
            a = re.search(r'GlobalRotateCoordSystem_Axis size="3">\s*(\S+)\s+(\S+)\s+(\S+)', settings_xml(pr))
            if not a or [abs(float(v)) for v in a.groups()] != [float(c == (axis or "Z").upper()) for c in "XYZ"]:
                raise SwxError("rotation axis is not %s (%s)" % (axis, a and a.groups()))
        if sym and set(symmetry_sides(pr)) != set(sym):
            raise SwxError("symmetry sides are %s, wanted %s" % (symmetry_sides(pr), sym))
    except Exception:
        delete_project(name)                              # no half-made project
        raise
    return pr


def symmetry_sides(pr):
    """Sides of the computational domain with the symmetry condition, e.g. ('ymin',)."""
    a = re.search(r"<ComputationalDomainSidesBCTypes[^>]*>([^<]*)<", settings_xml(pr))
    return tuple(n for n, v in zip(_SIDES, a.group(1).split()) if v == "2") if a else ()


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
    if reset_domain and pr.h.ProblemType == 1 and pr.p.EnableHeatTransferInSolids:
        model_domain(pr)
    return ok


def model_domain(pr):
    """Computational domain = the whole model (+ 0.1 % of its size on each side) -> domain(pr). This is the default
    domain of an INTERNAL analysis with heat conduction in solids (Technical Reference, "Computational Domain"),
    but a project made or reset through the API only gets the fluid region: walls, handles and lids are cut off and
    solid temperatures come out wrong. new_project / project_settings(conduction=True) and
    rebuild_project(reset_domain=True) call it."""
    lo, hi = bbox(cast(flow().sw.ActiveDoc, "IModelDoc2"))
    kw = {}
    for a, l, h in zip("xyz", lo, hi):
        kw[a + "min"], kw[a + "max"] = (l - 0.001 * (h - l)) / 1000, (h + 0.001 * (h - l)) / 1000
    return domain(pr, **kw)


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


def flow_features(pr):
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


def flow_feature(pr, name):
    """One of them by name (the raw NIK object, for params() / set_params())."""
    for f in _feats(pr):
        if f.Name == name:
            return f
    raise SwxError("no Flow feature %r; features: %s" % (name, [f.Name for f in _feats(pr)]))


def features(x):
    """flow_features(project) or, for a SOLIDWORKS document, swx.features(doc): the old name must not hide swx's."""
    return flow_features(x) if isinstance(x, Project) else swx.features(x)


def feature(x, name):
    """flow_feature(project, name) or, for a SOLIDWORKS document, swx.feature(doc, name)."""
    return flow_feature(x, name) if isinstance(x, Project) else swx.feature(x, name)


def set_feature(pr, name, **values):
    """Change parameter values of an existing feature, e.g. set_feature(pr, "Inlet Velocity1", Velocity=0.02).
    Results become stale: solve again."""
    set_params(flow_feature(pr, name), **values)


def delete_flow_feature(pr, name):
    return bool(flow_feature(pr, name).Delete())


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


def developed_inlet(pr, name, on=True):
    """'Fully developed flow' of an inlet flow condition: velocity profile and turbulence of a long pipe / duct
    instead of a flat profile. It can change flow splits and pressure drops a lot: set it when the task says so."""
    P, q = _prj(pr), EF("efdParameterType", "DevelopedBoundaryLayer")
    f = efd_feature(pr, name, "IBoundaryCondition")
    _xset(f.GetParameter(q), bool(on), "DevelopedBoundaryLayer")
    if not P.GetFeatures().AddUpdateFeature(P, f) \
            or bool(_xget(efd_feature(pr, name, "IBoundaryCondition").GetParameter(q))) != bool(on):
        raise SwxError("fully developed flow was not accepted on %r" % name)


def add_bc(pr, kind, faces, name=None, developed=False, **values):
    """Boundary condition on face objects (dicts from swx.faces() or IFace2).
    kind: 'InletVelocity', 'InletMassFlow', 'InletVolumetricFlow', 'OutletMassFlow', 'OutletVolumetricFlow',
    'OutletVelocity', 'StaticPressure', 'TotalPressure', 'EnvironmentPressure', 'RealWall', 'IdealWall'.
    values (SI): Velocity=, MassFlowRate=, VolumeFlowRate=, StaticPressure=, TotalPressure=,
    EnvironmentPressure=, Temperature=, WallTemperature= (set AdjustWallTemperature=True with it) ...
    developed=True = the inlet's 'Fully developed flow' box (developed_inlet() switches it later).
    The faces must touch the fluid (for an internal analysis: the INNER faces of the lids)."""
    def setup(f):
        set_params(f, BoundaryConditionType=BC(kind))
        if values:
            set_params(f, **values)
    f = _add(pr, 2, faces, name, setup)
    if developed:
        developed_inlet(pr, f.Name)
        f = flow_feature(pr, f.Name)
    return f


def goal_convergence(pr, name, on):
    """Use a surface / volume / global / point / equation goal for stopping the run (on=True, the default) or only watch it."""
    P = _prj(pr)
    f = efd_feature(pr, name, _goal_iface(pr, name))
    f.put_UseInConvergence(bool(on))
    if not P.GetFeatures().AddUpdateFeature(P, f) \
            or bool(efd_feature(pr, name, _goal_iface(pr, name)).get_UseInConvergence()) != bool(on):
        raise SwxError("could not change the convergence use of goal %r" % name)


def _goal_iface(pr, name):
    t = {n: k for n, k, u in efd_features(pr)}.get(name, "")
    if not t.endswith("Goal"):
        raise SwxError("%r is not a goal of the project" % name)
    return "I" + t


def add_surface_goal(pr, parameter, faces, calc="av", name=None, convergence=True):
    """Surface goal: parameter e.g. 'StaticPressure', 'TotalPressure', 'Velocity', 'MassFlow', 'VolumeFlow',
    'XForce', 'YForce', 'ZForce', 'NormalForce', 'ShearForce', 'Temperature', 'HeatTransferRate',
    'SolidTemperature' (see flow_enums()['nikGoalParameters_e']); calc 'av' / 'bulk' / 'min' / 'max'
    (ignored for integral quantities such as flow rates and forces). Goals must exist BEFORE solving. Every goal used
    for convergence changes when the run stops: convergence=False only watches the value."""
    def setup(f):
        g = f.GetInterface("IParameterGoal")
        e = g.SetParameter(GP(parameter))
        if e:
            raise SwxError("goal parameter %r rejected (%s)" % (parameter, e))
        g.SetValueToCalculate(GOAL_CALC[calc])
    f = _add(pr, 12, faces, name, setup)
    if not convergence:
        goal_convergence(pr, f.Name, False)
    return f


def add_volume_goal(pr, parameter, body=None, component=None, calc="av", name=None, convergence=True):
    """Volume goal on a body (part) or component (assembly) by name."""
    def setup(f):
        g = f.GetInterface("IParameterGoal")
        e = g.SetParameter(GP(parameter))
        if e:
            raise SwxError("goal parameter %r rejected (%s)" % (parameter, e))
        g.SetValueToCalculate(GOAL_CALC[calc])
    f = _add(pr, 13, None, name, setup, body=body, component=component)
    if not convergence:
        goal_convergence(pr, f.Name, False)
    return f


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


# ---------------------------------------------------------------- EFD API (the full object model)
# The add-in publishes its complete object model (IApplication of EFDApi.tlb) in the Running Object Table as
# "<SOLIDWORKS pid>EFDApiLibROT". Only its type library is not registered by the installer; efd() registers it
# for the current user on first use (HKCU\Software\Classes, no admin rights), efd_unregister() removes it.
EFD_TLB = os.path.join(FLOW_BIN, "EFDApi.tlb")
_EFD = {}


def _efd_lib():
    if not _EFD:
        if not os.path.exists(EFD_TLB):
            raise SwxError("EFDApi.tlb not found: " + EFD_TLB)
        t = pythoncom.LoadTypeLib(EFD_TLB)
        iid, en = {}, {}
        for i in range(t.GetTypeInfoCount()):
            ti, n = t.GetTypeInfo(i), t.GetDocumentation(i)[0]
            a = ti.GetTypeAttr()
            if a.typekind == pythoncom.TKIND_ENUM:
                en[n] = {ti.GetNames(ti.GetVarDesc(j).memid)[0]: ti.GetVarDesc(j).value for j in range(a.cVars)}
            else:
                iid[n] = a.iid
        _EFD.update(iid=iid, en=en, attr=t.GetLibAttr())
    return _EFD


def efd_registered():
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "TypeLib\\%s" % _efd_lib()["attr"][0]))
        return True
    except OSError:
        return False


def efd_register():
    """Register Flow's own EFDApi.tlb for the current user (needed once; without it every EFD call answers
    'Library not registered')."""
    import ctypes
    oa, p = ctypes.windll.oleaut32, ctypes.c_void_p()
    if oa.LoadTypeLibEx(EFD_TLB, 2, ctypes.byref(p)) or oa.RegisterTypeLibForUser(p, ctypes.c_wchar_p(EFD_TLB), None):
        raise SwxError("could not register " + EFD_TLB)


def efd_unregister():
    """Remove what efd_register() wrote. Call after quit_sw() if the machine must be left as found."""
    import ctypes, uuid
    a = _efd_lib()["attr"]          # (guid, lcid, syskind, major, minor, flags)
    g = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(str(a[0])).bytes_le)
    ctypes.windll.oleaut32.UnRegisterTypeLibForUser(ctypes.byref(g), a[3], a[4], a[1], a[2])
    return not efd_registered()


def EF(enum, name=None):
    """Value of an EFDApi enum member with or without the 'efd' prefix: EF('efdGoalType', 'XForceGoal') -> 9.
    EF('efdGoalType') -> the whole {name: value} dict."""
    e = _efd_lib()["en"][enum]
    if name is None:
        return e
    if isinstance(name, int):
        return name
    low = {k.lower(): v for k, v in e.items()}
    for k in (name, "efd" + name, "efd_" + name, enum + "_" + name):
        if k.lower() in low:
            return low[k.lower()]
    raise SwxError("%r is not in %s; e.g. %s" % (name, enum, ", ".join([k for k in e if name.lower()[:5] in k.lower()][:12] or list(e)[:12])))


def efd():
    """IApplication of the EFD API of the running SOLIDWORKS (silent mode: errors are returned, no boxes)."""
    flow()
    if not efd_registered():
        efd_register()
    want = "%dEFDApiLibROT" % sw_process()[0]
    rot, ctx = pythoncom.GetRunningObjectTable(), pythoncom.CreateBindCtx(0)
    for m in rot.EnumRunning():
        if m.GetDisplayName(ctx, None) == want:
            a = wc.dynamic.Dispatch(rot.GetObject(m).QueryInterface(pythoncom.IID_IDispatch))
            a.SetSilent()
            return a
    raise SwxError("the EFD API is not published by this SOLIDWORKS (Flow Simulation add-in not loaded?)")


def _q(obj, iface):
    """The object as another EFD interface (the API returns base interfaces: IFeature, IExcelParam ...)."""
    if obj is None:
        raise SwxError("EFD API returned nothing where %s was expected" % iface)
    o = getattr(obj, "_oleobj_", obj)
    return wc.dynamic.Dispatch(o.QueryInterface(_efd_lib()["iid"][iface], pythoncom.IID_IDispatch))


def _prj(pr=None):
    """EFD IProject of the active project."""
    d = efd().GetActiveDoc()
    p = d.GetActiveProject() if d is not None else None
    if p is None:
        raise SwxError("no active Flow project")
    if pr is not None and p.GetName() != pr.name:
        raise SwxError("project %r is not active (active: %r); call project(name)" % (pr.name, p.GetName()))
    return p


def _xget(p):
    """Value of an IExcelParam (bool / option number / number)."""
    if p is None:
        return None
    r = (p.GetBooleanValue, p.GetComboValue, p.GetValue)[p.GetValueType()](0)
    return r[1] if isinstance(r, tuple) else r


def _xset(p, v, what=""):
    if p is None:
        raise SwxError("parameter %s does not exist here" % what)
    t = p.GetValueType()
    ok = p.SetBooleanValue(bool(v)) if t == 0 else p.SetComboValue(int(v)) if t == 1 else p.SetValue(float(v))
    back = _xget(p)
    if ok is False or abs(float(back) - float(v)) > 1e-9 * max(1.0, abs(float(v))):
        raise SwxError("parameter %s rejected %r (reads %r)" % (what, v, back))


def efd_params(f):
    """{EFD parameter name: value} of an EFD feature that has parameters (tries every efdParameterType)."""
    out = {}
    for k, v in EF("efdParameterType").items():
        try:
            q = f.GetParameter(v)
            if q is not None:
                out[k[3:]] = _xget(q)
        except Exception:
            pass
    return out



def _check(pr, what):
    """Rebuild and raise with Flow's own message (the message is stale until a rebuild)."""
    p = _prj(pr)
    p.Rebuild(False, False, True, False, False, False)
    e = (p.GetLastRebuildError() or "").strip()
    if e:
        raise SwxError("%s: %s" % (what, e))


# ---- Engineering Database (read only)
_EDB_KIND = dict(gas=2, liquid=3, solid=5, fan=7, porous=8, surface=9, units=10, contact=18, realgas=21, perforated=22)
_SUBST = dict(gas=1, liquid=2, solid=3)
_EDBC = {}


def edb(kind, contains=""):
    """{name: uuid} of the Engineering Database items of a kind (gas, liquid, solid, fan, porous, surface
    (radiative), contact, units ...), optionally only the names containing a text. Reads only."""
    if kind not in _EDB_KIND:
        raise SwxError("database kind %r? one of %s" % (kind, sorted(_EDB_KIND)))
    if kind not in _EDBC:
        c, d = efd().GetEngineeringDatabase().GetEDBItems(_EDB_KIND[kind]), {}
        with fast_api():
            for i in range(1, c.GetCount() + 1):      # 1-based: GetItem(0) throws inside SOLIDWORKS
                it = c.GetItem(i)
                d.setdefault(it.GetName(), it.GetGUID())
        _EDBC[kind] = d
    return {k: v for k, v in _EDBC[kind].items() if contains.lower() in k.lower()}


def edb_uuid(kind, name, missing_ok=False):
    """uuid of a database item by its exact name (case ignored)."""
    if kind not in _EDB_KIND:
        raise SwxError("database kind %r? one of %s" % (kind, sorted(_EDB_KIND)))
    if kind not in _EDBC:                             # one quick look-up instead of listing 1000 items
        try:
            it = efd().GetEngineeringDatabase().GetEDBItems(_EDB_KIND[kind]).GetItemByName(name)
            if it is not None and it.GetName().lower() == name.lower():
                return it.GetGUID()
        except pythoncom.com_error:
            pass
    for k, v in edb(kind).items():
        if k.lower() == name.lower():
            return v
    if missing_ok:
        return None
    raise SwxError("no %s %r in the Engineering Database; similar: %s" % (kind, name, list(edb(kind, name[:4]))[:15]))


def _fluid_kind(name):
    for k in ("gas", "liquid"):
        if any(n.lower() == name.lower() for n in edb(k)):
            return k
    raise SwxError("fluid %r is neither a gas nor a liquid of the database" % name)


_WALLS = {"adiabatic": (1, None), "temperature": (2, "WallTemperature"), "heat_flux": (4, "SpecificHeatFlow"),
          "heat_rate": (3, "TotalHeatFlow"), "htc": (5, "HeatTransferCoefficient")}


def project_settings(pr, analysis=None, fluid=None, fluid_kind=None, conduction=None, solid=None, gravity=None,
                     transient=None, time_step=None, rotation=None, omega=None, radiation=None, flow=None, flow2d=None,
                     velocity=None, temperature=None, pressure=None, solid_temperature=None, wall=None, wall_value=None,
                     fluid_temperature=None, roughness=None, units=None, domain_box=None, exclude_cavities=None, fluid_flow=None):
    """What the Wizard / General Settings set, on an existing project (only what is given changes). SI.
    analysis   'internal' / 'external'
    fluid      database name of the only project fluid, 'Air', 'Water', 'Nitrogen' ... (gas or liquid is found;
               fluid_kind='gas'/'liquid' decides for names that are both, e.g. 'Methane'); a list of names =
               mixture of these fluids (then give concentrations() at every inlet)
    conduction True = heat conduction in solids (switching it on sets the domain of an internal project to the whole
               model, see model_domain); solid = default material name ('Copper', 'Steel Stainless 321')
    fluid_flow False = heat conduction in solids only (no fluid is solved)
    gravity    True (0, -9.81, 0), False or a vector
    transient  physical time of the run in s, or False; time_step = manual step in s
    rotation   'off', 'global', 'mixing' (local regions, averaging), 'sliding'; for 'global':
               omega (rad/s; the axis is chosen in new_project); standing walls: add_wall(..., stator=True)
    flow       'laminar', 'turbulent', 'both';  flow2d 'X' / 'Y' / 'Z' = 2D flow normal to that axis, or 'off'
    velocity   (vx, vy, vz) ambient (external) or initial velocity;  temperature, pressure: ambient / initial
    wall       default thermal wall condition of projects without conduction: 'adiabatic', 'temperature',
               'heat_flux', 'heat_rate', 'htc' (with fluid_temperature=); of projects with conduction these are the OUTER walls;
               wall_value = K, W/m2, W, W/m2/K.   roughness in m
    units      'SI (m-kg-s)', 'USA', ... (display only: this API stays SI)
    domain_box (xmin, xmax, ymin, ymax, zmin, zmax)
    Returns read_settings(pr)."""
    P = _prj(pr)
    G = P.GetGeneralSettings()
    if analysis is not None:
        t = {"external": 0, "internal": 1}[analysis]
        if G.GetProblemType() != t:
            G.SetProblemType(True, True, t)
            P.Rebuild(True, True, True, False, False, False)      # at once: a model without a cavity has just failed as an
            G = P.GetGeneralSettings()                             # internal project, and that failure sticks otherwise
    if fluid is not None:
        fluids = [fluid] if isinstance(fluid, str) else list(fluid)
        k = fluid_kind or _fluid_kind(fluids[0])
        us, S = [edb_uuid(k, f) for f in fluids], P.GetProjectSubstances()
        G.SetFluidType(_SUBST[k])
        for f, u in zip(fluids, us):
            if not S.AddSubstance(_SUBST[k], u) or not S.SetDefaultFluid(u, True):
                raise SwxError("fluid %r not accepted" % f)
        for n in _project_fluids(pr):                  # the template's own fluid stays listed but unused
            for kk in ("gas", "liquid"):
                if n in edb(kk) and edb(kk)[n] not in us:
                    S.SetDefaultFluid(edb(kk)[n], False)
    grow = False
    if conduction is not None:
        grow = bool(conduction) and not G.GetConduction()
        G.SetConduction(bool(conduction))
    if fluid_flow is not None:
        G.SetFluidFlow(bool(fluid_flow))
    if solid is not None:
        u, S = edb_uuid("solid", solid), P.GetProjectSubstances()
        S.AddSubstance(3, u)
        if not S.SetDefaultSolid(u):
            raise SwxError("default solid %r not accepted" % solid)
    if transient is not None:
        G.SetTransient(bool(transient))
        if transient:
            c = P.GetCalculationControlOptions()
            f = c.GetFinishConditions()
            f.SetUseMaxPhysTime(True)
            f.SetMaxPhysTime(float(transient))
            for off in (f.SetUseMaxIter, f.SetUseMaxTravels, f.SetUseGoalsConv, f.SetUseMaxCPUTime, f.SetUseMinRefinementNum):
                off(False)
            P.ApplyCalculationControlOptions(c, True)
    if time_step is not None:
        G.SetEnableManualTimeStep(True)
        _xset(G.GetParameter(EF("efdParameterType", "ManualTimeStep")), time_step, "time step")
    if rotation is not None:
        G.SetRotationType({"off": 0, "global": 1, "mixing": 2, "sliding": 3}[rotation])
    if radiation is not None:
        G.SetRadiation(bool(radiation))
    if flow is not None:
        G.SetFlowType({"laminar": 0, "turbulent": 1, "both": 2}[flow])
    if flow2d is not None:
        G.SetFlowSpaceType({"off": 0, "X": 1, "Y": 2, "Z": 3}[flow2d])
    A = _q(G.GetAmbientParameters(), "IAmbientParameters")

    def amb(name, v):
        _xset(A.GetParameter(EF("efdParameterType", name)), v, name)
    if gravity is not None:
        G.SetGravitation(bool(gravity))
        if gravity:
            for n, v in zip("XYZ", (0.0, -9.81, 0.0) if gravity is True else gravity):
                amb("Gravitation" + n, v)
    if omega is not None:
        amb("AngularVelocityTimeDependent", omega)
    if velocity is not None:
        for n, v in zip("XYZ", velocity):
            amb("Velocity" + n, v)
    if temperature is not None:
        amb("Temperature", temperature)
    if pressure is not None:
        amb("efdAmbientStaticPressure", pressure)
    if solid_temperature is not None:
        amb("SolidTemperature", solid_temperature)
    if wall is not None:
        n, par = _WALLS[wall]
        if G.GetConduction() and G.GetProblemType() == 0:
            raise SwxError("an external project with conduction has no outer wall condition (it would be ignored without "
                           "a message): use analysis='internal', also for heat conduction in solids only")
        if G.GetConduction():
            A.put_DefaultExternalWallHeatCondition(n)
        else:
            A.put_DefaultWallHeatCondition(n)
        if par:
            amb(par, wall_value)
        if fluid_temperature is not None:
            amb("ExternalFluidTemperature", fluid_temperature)
    if roughness is not None:
        amb("SurfaceRoughness", roughness)
    if units is not None:
        P.SetUnitsSystem(_q(efd().GetEngineeringDatabase().GetEDBItemByUUID(edb_uuid("units", units)), "IEDBUnitSystem"))
    if exclude_cavities is not None:
        G.put_ExcludeCaviteswithoutFC(bool(exclude_cavities))
    if grow and domain_box is None and G.GetProblemType() == 1:
        model_domain(pr)
    if domain_box is not None:
        domain(pr, **dict(zip(("xmin", "xmax", "ymin", "ymax", "zmin", "zmax"), domain_box)))
    _check(pr, "project settings")
    return read_settings(pr)


def concentrations(pr, name=None, **fractions):
    """MASS fractions of the project fluids of a mixture (sum 1) at the inlet condition `name`, or with name=None the
    initial / ambient ones: concentrations(pr, "IN1", Methane=0.3, Nitrogen=0.7); names with blanks: **{"Carbon dioxide": 1}.
    Without values: only read. Returns {fluid: mass fraction}. Results: "Mass Fraction of ..." / "Volume Fraction of ..."
    in result_parameters(pr)."""
    P, t = _prj(pr), EF("efdParameterType", "FluidSubstanceConc")
    G = P.GetGeneralSettings()

    def params_():
        o = efd_feature(pr, name, "IBoundaryCondition") if name else _q(G.GetAmbientParameters(), "IAmbientParameters")
        d = {}
        for n in _project_fluids(pr):
            u = edb_uuid(kind, n, missing_ok=True)
            q = o.GetParameter2(t, u) if u else None
            if q is not None:
                d[n] = q
        return o, d
    kind = {1: "gas", 2: "liquid"}[G.GetFluidType()]
    f, q = params_()
    if fractions:
        low = {n.lower(): n for n in q}
        bad = [k for k in fractions if k.lower() not in low]
        if bad or abs(sum(fractions.values()) - 1) > 1e-6:
            raise SwxError("mass fractions must be of the project fluids %s and sum to 1" % list(q))
        want = {n: 0.0 for n in q}
        want.update({low[k.lower()]: float(v) for k, v in fractions.items()})
        for n, v in want.items():
            _xset(q[n], v, n)
        if name and not P.GetFeatures().AddUpdateFeature(P, f):
            raise SwxError("concentrations refused at %r: %s" % (name, P.GetLastRebuildError()))
        f, q = params_()
        got = {n: _xget(x) for n, x in q.items()}
        if any(abs(got[n] - want[n]) > 1e-6 for n in want):
            raise SwxError("concentrations read back as %s" % got)
    return {n: _xget(x) for n, x in q.items()}


def _project_fluids(pr):
    return [pr.h.GetSubstanceUUIDAndName(i)[-1] for i in range(pr.h.FluidSubstancesCount)]


def read_settings(pr):
    """The settings project_settings() can change, read back from the project."""
    G = _prj(pr).GetGeneralSettings()
    A = _q(G.GetAmbientParameters(), "IAmbientParameters")

    def amb(n):
        try:
            return _xget(A.GetParameter(EF("efdParameterType", n)))
        except Exception:
            return None
    return dict(analysis={0: "external", 1: "internal"}.get(G.GetProblemType()), fluids=_project_fluids(pr),
                fluid_type={1: "gas", 2: "liquid"}.get(G.GetFluidType(), G.GetFluidType()), conduction=bool(G.GetConduction()), fluid_flow=bool(G.GetFluidFlow()),
                gravity=tuple(amb("Gravitation" + c) for c in "XYZ") if G.GetGravitation() else False, transient=bool(G.GetTransient()), radiation=bool(G.GetRadiation()),
                rotation={0: "off", 1: "global", 2: "mixing", 3: "sliding"}.get(G.GetRotationType()), omega=amb("AngularVelocityTimeDependent"),
                flow={0: "laminar", 1: "turbulent", 2: "both"}.get(G.GetFlowType()),
                flow2d={0: "off", 1: "X", 2: "Y", 3: "Z"}.get(G.GetFlowSpaceType()),
                velocity=tuple(amb("Velocity" + c) for c in "XYZ"), temperature=amb("Temperature"),
                pressure=amb("efdAmbientStaticPressure"), units=P_units(pr), domain=domain(pr))


def P_units(pr):
    return _q(_prj(pr).GetUnitsSystem(), "IEDBItem").GetName()


def settings_xml(pr):
    """Everything Flow stores about the project, as XML text (written next to the results as <n>.xmlconfig):
    the independent read-back for any setting - database items, formulas, references, wall conditions."""
    _prj(pr).GetSolver().UpdateConfigAndDataFiles(True, True)
    for f in os.listdir(pr.folder):
        if f.endswith(".xmlconfig"):
            return open(os.path.join(pr.folder, f), encoding="utf-8", errors="replace").read()
    raise SwxError("no .xmlconfig in " + pr.folder)


# ---- EFD features
def efd_features(pr):
    """[(name, type name, uuid)] of ALL project features: also global / point / equation goals, fans, porous
    media, result plots."""
    en = {v: k[3:] for k, v in EF("efdFeatureType").items()}
    out = []
    for x in _prj(pr).GetFeatures().GetFeatures1(True) or ():
        x = wc.dynamic.Dispatch(x)
        out.append((x.GetName(), en.get(x.GetType(), x.GetType()), x.GetUUID()))
    return out


def efd_feature(pr, name, iface="IFeature"):
    for x in _prj(pr).GetFeatures().GetFeatures1(True) or ():
        x = wc.dynamic.Dispatch(x)
        if x.GetName() == name:
            return _q(x, iface)
    raise SwxError("no feature %r; there are %s" % (name, [f[0] for f in efd_features(pr)]))


def delete_efd_feature(pr, name):
    P = _prj(pr)
    return bool(P.GetFeatures().RemoveFeature(efd_feature(pr, name).GetUUID()))


def _refs_of(pr, faces=None, body=None, component=None, tag=""):
    """(uuids, names) of references to faces or a body / component, as EFD features take them. Made with a
    temporary goal; returns also its name: delete it after the new feature exists."""
    tmp = "swx_ref_tmp" + tag
    if faces is not None:
        add_surface_goal(pr, "StaticPressure", faces, name=tmp)
    else:
        add_volume_goal(pr, "StaticPressure", body=body, component=component, name=tmp)
    r = efd_feature(pr, tmp, "IPreFeature").GetTopologicalReferencesUUIDsAndNames(None, None)
    return list(r[0]), list(r[1]), tmp


def _efd_add(pr, ftype, iface, name, setup, faces=None, body=None, component=None):
    P = _prj(pr)
    if name and name in [f[0] for f in efd_features(pr)]:
        raise SwxError("a feature called %r already exists" % name)
    tmp = None
    try:
        f = _q(P.GetFeatures().CreateFeature(EF("efdFeatureType", ftype)), iface)
        if faces is not None or body is not None or component is not None:
            u, n, tmp = _refs_of(pr, faces, body, component)
            for uu, nn in zip(u, n):               # (the array setter answers 'Memory is locked' from outside)
                f.AddTopologicalReferenceUUIDAndName(uu, nn)
        if name:
            f.DisableAutomaticNameChange()
            f.SetName(name)
        setup(f)
        if not P.GetFeatures().AddUpdateFeature(P, f):
            raise SwxError("%s %r was refused: %s" % (ftype, name, P.GetLastRebuildError()))
    finally:
        if tmp and tmp in [f[0] for f in efd_features(pr)]:
            delete_efd_feature(pr, tmp)
    try:
        _check(pr, "%s %r" % (ftype, name))
    except SwxError:
        P.GetFeatures().RemoveFeature(f.GetUUID())
        raise
    return f


def _goal_setup(parameter, calc, convergence):
    if parameter.endswith("Goal"):
        parameter = parameter[:-4]
    t = EF("efdGoalType", parameter + "Goal")
    integral = re.search(r"Force|Flow|Moment|MassInVolume", parameter) is not None
    c = 0 if integral else {"min": 1, "av": 2, "average": 2, "max": 3, "bulk": 4}[calc]

    def setup(f):
        f.put_GoalType(t)
        f.put_CalculateValue(c)
        f.put_UseInConvergence(bool(convergence))
    return setup


def add_global_goal(pr, parameter, calc="av", name=None, convergence=True):
    """Goal over the whole domain: 'XForce', 'StaticPressure', 'Velocity', 'Temperature', 'SolidTemperature' ...
    (EF('efdGoalType')); calc min / av / max / bulk (ignored for forces and flow rates)."""
    _efd_add(pr, "GlobalGoal", "IGlobalGoal", name, _goal_setup(parameter, calc, convergence))


def add_point_goal(pr, parameter, x, y, z, name=None, convergence=True):
    """Goal at a point given in metres (model axes), in the fluid: create it after the openings (without them there is
    no fluid region yet)."""
    base = _goal_setup(parameter, "av", convergence)

    def setup(f):
        base(f)
        f.SetPointDefType(EF("efdPointDefType", "efd_by_Coordinates"))
        f.SetX(float(x)); f.SetY(float(y)); f.SetZ(float(z))
    try:
        _efd_add(pr, "PointGoal", "IPointGoal", name, setup)
    except SwxError as e:
        if "valid region" not in str(e):
            raise
        raise SwxError("%s Either the point is not in the fluid (or the project has no openings yet), or this SOLIDWORKS "
                       "session has worked on an external project before: then save, quit_sw(), flow_start() and repeat "
                       "(or use point_value after the run)" % e)


def add_equation_goal(pr, name, formula, convergence=False):
    """Formula of other goals, their names in braces: add_equation_goal(pr, 'dP', '{p in} - {p out}').
    Operators + - * / ^ and functions as in the UI; numbers in SI. The goals must exist already."""
    ids = {n: u for n, t, u in efd_features(pr) if t.endswith("Goal")}

    def sub(m):
        if m.group(1) not in ids:
            raise SwxError("formula uses goal %r; goals: %s" % (m.group(1), sorted(ids)))
        return "{%s}" % ids[m.group(1)]
    fm = re.sub(r"\{([^{}]+)\}", sub, formula)

    def setup(f):
        f.put_Formula(fm)
        f.put_UseInConvergence(bool(convergence))
    _efd_add(pr, "EquationGoal", "IEquationGoal", name, setup)


def _entity(pr, uuid):
    r = _prj(pr).GetEntity(uuid, 0, None)
    e = r[-1] if isinstance(r, tuple) else r
    if e is None:
        raise SwxError("no model entity for the reference")
    return e


def enable_body(pr, enable, body=None, component=None):
    """Component Control: enable=False makes Flow treat a body / component as fluid space (bodies that only
    define a porous medium or a rotating region are switched off by the helpers). Returns its state."""
    u, n, tmp = _refs_of(pr, None, body, component)
    try:
        ent, X = _entity(pr, u[0]), _prj(pr).GetComponentExplorer()
        X.EnableBodyOrComponent(ent, bool(enable), EF("efdMeshType", "bcf"))
        r = X.IsDisabledBodyOrComponent(ent, EF("efdMeshType", "bcf"), False)
    finally:
        delete_efd_feature(pr, tmp)
    off = bool(r[0] if isinstance(r, tuple) else r)
    if off == bool(enable):
        raise SwxError("component control did not change for %s" % (body or component))
    return not off


def _setp(f, **values):
    for k, v in values.items():
        if v is not None:
            _xset(f.GetParameter(EF("efdParameterType", k)), v, k)


def add_solid_material(pr, material, body=None, component=None, name=None):
    """Solid material (Engineering Database name) of a body / component, instead of the project default."""
    u, P = edb_uuid("solid", material), _prj(pr)
    P.GetProjectSubstances().AddSubstance(3, u)
    return _efd_add(pr, "MaterialCondition", "IMaterialCondition", name, lambda f: f.SetEDBSolidUUID(u, P), body=body, component=component)


def add_rotating_region(pr, omega, body=None, component=None, name=None):
    """Rotating region (rad/s) = a body of revolution around the rotor, larger than the rotor. The project must have
    rotation='mixing' (averaging) or 'sliding'. Sign by the axis of the region body: check the velocity field.
    The body is switched off as a solid. Walls inside the region that stand still: add_wall(..., stator=True)."""
    if read_settings(pr)["rotation"] not in ("mixing", "sliding"):
        raise SwxError("switch local rotating regions on first: project_settings(pr, rotation='mixing')")
    enable_body(pr, False, body, component)            # first: "Cannot create rotating region on enabled bodies"
    return _efd_add(pr, "RotReg", "ILocalRotationRegion", name, lambda f: _setp(f, AngularVelocityTimeDependent=omega), body=body, component=component)


def add_wall(pr, faces, name=None, temperature=None, htc=None, fluid_temperature=None, omega=None, axis="Z",
             stator=False, roughness=None):
    """Real wall on faces that touch the fluid:
    temperature (K); htc (W/m2/K) WITH temperature and fluid_temperature: the wall gives q = htc * (temperature -
    fluid_temperature); omega (rad/s) = spinning wall about a model axis 'X' / 'Y' / 'Z' through the origin;
    stator=True = standing wall in a rotating frame; roughness (m).
    (A translating wall and a condition on faces without fluid are stored by Flow but change nothing: not offered.)"""
    if htc is not None and (temperature is None or fluid_temperature is None):
        raise SwxError("htc needs temperature= (wall) and fluid_temperature= (reference): q = htc * (Tw - Tref); "
                       "htc alone is stored but ignored by the solver")

    def setup(f):
        f.put_FCType(EF("efdFlowConditionType", "FCRealWall"))
        if temperature is not None:
            _setp(f, WallTempSetUp=1, WallTemperature=temperature)
        if htc is not None:
            _setp(f, HeatTransferCoefficientSetUp=1, HeatTransferCoefficient=htc, ExternalFluidTemperature=fluid_temperature)
        if roughness is not None:
            _setp(f, RoughnessSetUp=1, SurfaceRoughness=roughness)
        if omega is not None or stator:
            f.SetMovingWall(True)
            if stator:
                f.SetWallVelocityType(EF("efdMovingWallType", "MWStator"))
            else:
                f.SetWallVelocityType(EF("efdMovingWallType", "MWSwirl"))
                f.SetMovingWallsAxis("XYZ".index(axis.upper()))
                _setp(f, AngularVelocity=omega)
    return _efd_add(pr, "BoundaryCondition", "IBoundaryCondition", name, setup, faces=faces)


def add_contact_resistance(pr, faces, resistance=None, solid=None, thickness=None, name=None):
    """Thermal contact resistance on the faces where two solids touch: resistance (m2 K/W), or a thin layer of a
    database solid (edb('solid')) of thickness (m)."""
    if (resistance is None) == (solid is None or thickness is None):
        raise SwxError("give resistance=, or solid= with thickness=")
    fl = [faces] if isinstance(faces, dict) else list(faces)

    def setup(f):
        if resistance is not None:
            # the 'fixed value' types (m2 K/W) make the solver refuse to start; the total K/W is accepted
            f.put_ContactResistanceType(EF("efdContResistType", "ThermContResIntegralType"))
            _setp(f, ThermalResistanceIntegral=resistance / (sum(x["area"] for x in fl) * 1e-6))
        else:
            f.put_ContactResistanceType(EF("efdContResistType", "MaterialThicknessType"))
            f.SetEDBSolidUUID(edb_uuid("solid", solid))
            _setp(f, MaterialThickness=thickness)
    return _efd_add(pr, "ContResist", "IContResist", name, setup, faces=fl)


def fan_curve(name):
    """[(volume flow m3/s (kg/s for a mass-flow curve), static pressure difference Pa)] of a fan curve of the Engineering Database."""
    it = _q(efd().GetEngineeringDatabase().GetEDBItemByUUID(edb_uuid("fan", name)), "IEDBFan")
    t = it.GetMassFlowTable() if it.GetMassOrVolumetric() else it.GetVolumetricFlowTable()
    v = [float(x) for x in str(t).split("\\") if x.strip()]
    return list(zip(v[0::2], v[1::2]))


def _bstrs(v):
    """String array argument (a plain list fails with 'Memory is locked')."""
    return wc.VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_BSTR, list(v))


def add_fan(pr, curve, faces, kind="inlet", outlet_faces=None, name=None, pressure=None, temperature=None):
    """Fan with a curve of the Engineering Database (names: edb('fan', 'text'), points: fan_curve(name)).
    kind 'inlet'  = external inlet fan, blows from the ambient into the model through the given lid faces
         'outlet' = external outlet fan;  'internal' = between `faces` (where the fan takes the fluid in) and
         `outlet_faces` (where it blows it out) of a body inside the flow.
    The curve gives (outlet static pressure) - (intake total pressure) at the computed flow (checked, 0.5 %).
    pressure (Pa) = ambient pressure at the outer side, temperature (K) of the fluid it brings in."""
    u = edb_uuid("fan", curve)
    P = _prj(pr)
    tmp = None
    if kind == "internal" and not outlet_faces:
        raise SwxError("an internal fan needs outlet_faces")

    def setup(f):
        f.put_FanType(EF("efdFanType", {"inlet": "ExternalInletFan", "outlet": "ExternalOutletFan", "internal": "InternalFan"}[kind]))
        f.PutEDBFanUUID(P, u)
        if kind != "inlet":
            f.SetOutletFacesUUIDsAndNames(_bstrs(uo), _bstrs(no))     # without it the fan is stored but blows nothing
        if pressure is not None:
            _setp(f, ReferenceFanStaticPressure=pressure)
        if temperature is not None:
            _setp(f, Temperature=temperature)
    if kind != "inlet":
        uo, no, tmp = _refs_of(pr, faces, tag="2")         # Flow's "outlet" = where the fluid leaves the domain = intake
    try:
        return _efd_add(pr, "Fan", "IFan", name, setup, faces=outlet_faces if kind == "internal" else faces)
    finally:
        if tmp:
            delete_efd_feature(pr, tmp)


def add_porous(pr, medium, body=None, component=None, name=None):
    """Porous medium of the Engineering Database (edb('porous')) in a body / component; the body is switched off
    as a solid first. Its law (resistance, porosity) is in settings_xml(pr), section DB_Porous."""
    u, P = edb_uuid("porous", medium), _prj(pr)
    enable_body(pr, False, body, component)
    return _efd_add(pr, "PorousFeature", "IPorousFeature", name, lambda f: f.SetEDBPorousUUID(u), body=body, component=component)


def _dyn(o):
    """Dynamic wrapper of an item of an array result."""
    return wc.dynamic.Dispatch(o._oleobj_ if hasattr(o, "_oleobj_") else o)


# ---- results through the EFD API (tables and pictures of any selection, after the solve) ----
def _load_results(pr):
    P = _prj(pr)
    R = P.GetResults()
    R.LoadLastResults(EF("efdResultsFileType", "FLD"))
    return P, R


def result_parameters(pr, contains=""):
    """Names of the result parameters (as in the Flow result lists) that contain the text."""
    P, R = _load_results(pr)
    return sorted(n for n in (_dyn(p).GetName() for p in R.GetVisualizationParameters().GetParams()) if contains.lower() in n.lower())


def _vis_uuid(R, name):
    d = {}
    for p in R.GetVisualizationParameters().GetParams():
        p = _dyn(p)
        d[p.GetName().lower()] = p.GetUUID()
    if name.lower() not in d:
        near = [k for k in d if name.lower() in k]
        raise SwxError("no result parameter %r; near: %s (list: result_parameters(pr))" % (name, near[:12]))
    return d[name.lower()]


def _replace_feature(pr, name):
    if any(f[0] == name for f in efd_features(pr)):
        delete_efd_feature(pr, name)


def _geom_ref(f, kind, uuid=None, name=None, pos=None):
    g = f.CreateReference()
    r = g.GetProperties()
    if uuid:
        r.SetUUID(uuid)
        r.SetName(name)
    r.SetType(EF("efdPostGeomReferenceType", kind))
    if pos is not None:
        r.SetPlanePos(pos)
    f.AddReference(g)


def _parameters(pr, enum, iface, kind, params, name, **sel):
    import tempfile
    P, R = _load_results(pr)
    ids = [_vis_uuid(R, p) for p in ([params] if isinstance(params, str) else params)]
    _replace_feature(pr, name)
    Fe = P.GetFeatures()
    u, n, tmp = _refs_of(pr, **sel)
    path = os.path.join(tempfile.gettempdir(), "swx_flow_params_%d.xlsx" % os.getpid())
    if os.path.exists(path):
        os.remove(path)
    try:
        f = _q(Fe.CreateFeature(enum), iface)
        for a, b in zip(u, n):
            _geom_ref(f, kind, a, b)
        pp = f.GetSurfVolParametersPlotProps().Get_IParametersPlotProps()
        for i in ids:
            pp.AddParameter(R.ToVisParam(i))
        f.DisableAutomaticNameChange()
        f.SetName(name)
        if not Fe.AddUpdateFeature(P, f):
            raise SwxError("Flow refused the parameter table (%s)" % P.GetLastRebuildError())
        ex = f.Build(P)
        if ex is None or not _q(ex, "ISurfVolParametersExporter").ExportToExcel(path, 2, True):
            raise SwxError("Flow gave no parameter table: is the project solved, and is the selection wetted by the fluid?")
    finally:
        delete_efd_feature(pr, tmp)
        _replace_feature(pr, name)
    rows = [r for s in read_xls(path).values() for r in s]
    os.remove(path)
    loc, integ, on = {}, {}, False
    for r in rows:
        r = r + [None] * 16
        if r[1] == "Local Parameter":
            on = True
            hl, hi = r, r
            split = next((i for i, x in enumerate(r) if x == "Integral Parameter"), None)
        elif on:
            if r[1] and r[2] is not None:
                loc[r[1]] = {str(hl[i]).lower(): r[i] for i in range(2, split or 8) if hl[i] and r[i] is not None}
            if split and r[split] and r[split + 1] is not None:
                integ[r[split]] = {str(hi[i]).lower(): r[i] for i in range(split + 1, len(r)) if hi[i] and r[i] is not None}
    if not loc and not integ:
        raise SwxError("empty parameter table for %s" % (params,))
    return {"local": loc, "integral": integ}


def surface_parameters(pr, params, faces, name="swx surface parameters"):
    """Table of result parameters on model faces, after the solve (no goal needed).
    params: names from result_parameters(pr). Returns {"local": {"Pressure [Pa]": {"minimum", "maximum",
    "average", "bulk average", "surface area [m^2]"}}, "integral": {"Heat Transfer Rate [W]": {"value", ...}}}."""
    return _parameters(pr, 92, "ISurfaceParametersPlot", "GeomReferenceFace", params, name, faces=faces)


def volume_parameters(pr, params, body=None, component=None, name="swx volume parameters"):
    """Like surface_parameters, for a solid / porous / switched-off body or a component."""
    return _parameters(pr, 99, "IVolumeParametersPlot", "GeomReferenceSolidBody" if body else "GeomReferenceComponent",
                       params, name, body=body, component=component)


_PLANES = {"XY": (0, "front"), "XZ": (1, "top"), "YZ": (2, "right")}


def _picture(pr, f, iface, path, view, size, box, pos=0):
    from PIL import Image
    P = _prj(pr)
    name = f.GetName()
    for n, t, u in efd_features(pr):                          # other visible plots would cover this one
        if n != name and t in ("PostCutPlot_Feature", "PostSurfacePlot_Feature", "PostFlowTrajectory_Feature"):
            try:
                efd_feature(pr, n).Show(P, False)
            except pythoncom.com_error:
                pass
    f = _q(efd_feature(pr, name), iface)                      # the stored feature, not the one just built
    if iface == "ICutPlot":
        f.UpdatePlane()                                       # puts the plane back to 0: set the position after it
        f.Get1Ref().GetProperties().SetPlanePos(pos / 1e3)
    try:
        f.Show(P, True)
    except pythoncom.com_error:
        raise SwxError("Flow could not display the plot %r (%s)" % (name, P.GetLastRebuildError()))
    doc = active_doc()
    doc.ShowNamedView2("", VIEWS[view])
    v = cast(doc.ActiveView, "IModelView")
    old = v.DisplayMode
    try:
        v.DisplayMode = K.swViewDisplayMode_Wireframe        # a shaded model hides the plot
        if box:
            snapshot(doc, path, view, size, box)
            v.DisplayMode = K.swViewDisplayMode_Wireframe
        else:
            doc.ViewZoomtofit2()
        doc.GraphicsRedraw2()
        bmp = os.path.splitext(os.path.abspath(path))[0] + ".bmp"
        if not doc.SaveBMP(bmp, size[0], size[1]):
            raise SwxError("SaveBMP failed")
        Image.open(bmp).save(path)
        os.remove(bmp)
    finally:
        v.DisplayMode = old
        try:
            f.Show(P, False)
        except pythoncom.com_error:
            pass
    return os.path.abspath(path)


def _palette(R, f, element, param, limits):
    p = f.EditPalette(element)
    p.SetParameter(_vis_uuid(R, param))
    if limits:
        p.GetParamMin().SetCustom(float(limits[0]))
        p.GetParamMax().SetCustom(float(limits[1]))
    f.FinishModifyPalettes()


def cut_plot(pr, param, plane, pos, path, vectors=False, limits=None, view=None, size=(1200, 750), box=None, name="swx cut plot"):
    """PNG of a contour cut plot: param from result_parameters(pr), plane 'XY' / 'XZ' / 'YZ' at pos (mm along its
    normal), vectors=True adds velocity vectors. LOOK at it with Read. limits=(min, max) had no effect on the
    legend when last tried (it kept the global range): read the scale from the picture."""
    P, R = _load_results(pr)
    _vis_uuid(R, param)
    _replace_feature(pr, name)
    Fe = P.GetFeatures()
    f = _q(Fe.CreateFeature(80), "ICutPlot")
    pp = _q(f.GetGeomPlotProps(), "ICutPlotProps")
    d = pp.Get_IPlaneDefinitionProps()
    d.SetSectionDefMode(4)
    d.SetXYZPlane(_PLANES[plane.upper()][0])
    _geom_ref(f, "GeomReferencePlane", pos=pos / 1e3)
    pp.SetContours_Display(True)
    pp.SetVectors_Display(bool(vectors))
    _palette(R, f, 0, param, limits)
    f.DisableAutomaticNameChange()
    f.SetName(name)
    if not Fe.AddUpdateFeature(P, f):
        raise SwxError("Flow refused the cut plot (%s)" % P.GetLastRebuildError())
    return _picture(pr, f, "ICutPlot", path, view or _PLANES[plane.upper()][1], size, box, pos)


def surface_plot(pr, param, faces, path, limits=None, view="iso", size=(1200, 750), box=None, name="swx surface plot"):
    """PNG of a contour plot on model faces."""
    P, R = _load_results(pr)
    _vis_uuid(R, param)
    _replace_feature(pr, name)
    Fe = P.GetFeatures()
    u, n, tmp = _refs_of(pr, faces=faces)
    try:
        f = _q(Fe.CreateFeature(82), "ISurfacePlot")
        for a, b in zip(u, n):
            _geom_ref(f, "GeomReferenceFace", a, b)
        f.GetGeomPlotProps().SetContours_Display(True)
        _palette(R, f, 0, param, limits)
        f.DisableAutomaticNameChange()
        f.SetName(name)
        if not Fe.AddUpdateFeature(P, f):
            raise SwxError("Flow refused the surface plot (%s)" % P.GetLastRebuildError())
    finally:
        delete_efd_feature(pr, tmp)
    return _picture(pr, f, "ISurfacePlot", path, view, size, box)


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


def solver_info(pr):
    """{line label: text} of the solver's own <n>.info file of the last run: 'Status', 'Total cells', 'Fluid cells',
    'Iterations', 'Travels', 'Iterations per 1 travel' ..."""
    out = {}
    for f in os.listdir(pr.folder) if os.path.isdir(pr.folder) else ():
        if f.endswith(".info"):
            for l in open(os.path.join(pr.folder, f), encoding="utf-8", errors="replace"):
                k, c, v = l.partition(":")
                if c and v.strip():
                    out.setdefault(k.strip(), v.strip())
    return out


def _stop_reason(pr, info):
    """Why the run ended, from the finish conditions and what was reached."""
    if info["killed"] or not info["ok"]:
        return "ended early"
    c, t, n = calc_options(pr), info["travels"], info["iterations"] or 0
    if c["max_iterations"][0] and n >= c["max_iterations"][1]:
        return "maximum iterations"
    if c["max_travels"][0] and t is not None and t >= c["max_travels"][1] - 0.01:
        return "maximum travels"
    if not c["goals_convergence"]:
        return "other finish condition"
    try:
        g = [x for x in goals(pr).values() if x["in_convergence"]]
    except Exception:
        return "unknown"
    if not g:
        return "Flow's internal criteria (no goals)"
    return "goals converged" if all(x["progress"] >= 99.9 for x in g) else "other finish condition"


def solve(pr, mesh=True, new=True, timeout=900, log=print, min_free_gb=None, attempts=8, full=False):
    """Mesh (mesh=True) and solve the project, blocking -> dict(ok, seconds, cells, iterations, travels, stop, attempts,
    result_mb, free_gb, folder). travels = passes of the flow through the domain, stop = why the run ended.
    With default options a run ends when the goals (without goals: Flow's internal criteria) have converged, often after
    1.5-2 travels: flow values are settled then, temperatures of SOLIDS may not be. full=True runs to the travels limit
    (goal convergence is switched off for this run only). new=True starts a new calculation, False continues the stored one.
    - Refuses when the disk has less than MIN_FREE_GB free (results go next to the model).
    - timeout (s): a watchdog ends the solver processes THIS solve started; the call then returns ok=False.
    - The solver sometimes ends at its start without a message (3 of 8 identical runs of a small transient project,
      no steady one): only that case - no iteration done, no rebuild error, not timed out - is repeated, up to
      `attempts` times; "attempts" in the result says how many were needed.
    - The solver monitor window is closed automatically. Calls from the same script must wait: the COM
      call returns only when the run is over."""
    if full and calc_options(pr)["goals_convergence"]:
        calc_options(pr, goals_convergence=False)
        try:
            return solve(pr, mesh, new, timeout, log, min_free_gb, attempts)
        finally:
            calc_options(pr, goals_convergence=True)
    need = MIN_FREE_GB if min_free_gb is None else min_free_gb
    for n in range(1, attempts + 1):
        fg = free_gb(pr.folder[:3])
        if fg < need:
            raise SwxError("only %.2f GB free on %s (< %.1f): clean results before solving" % (fg, pr.folder[:3], need))
        ok, dt, killed = _solve_once(pr, mesh, new, timeout)
        info = dict(ok=ok and not killed, seconds=round(dt, 1), killed=killed, folder=pr.folder, cells=None, iterations=None,
                    attempts=n)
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
        if info["ok"] or killed or not new or info["iterations"] or pr.p.GetLastRebuildError():
            break
    if not ok and dt < 3 and not killed:
        raise SwxError("Solve refused to start (%s). Usual cause: the project uses user-defined substances that are "
                       "missing from this machine's Engineering Database (the 'Add All / Cancel' box at opening was "
                       "cancelled), no fluid volume (openings without lids, closed cavity: exclude_cavities=False), "
                       "or a rebuild error." % (pr.p.GetLastRebuildError() or "no message"))
    try:
        info["travels"] = float(solver_info(pr)["Travels"])
    except (KeyError, ValueError, OSError):
        info["travels"] = None
    info["stop"] = _stop_reason(pr, info)
    info["result_mb"] = round(folder_mb(pr.folder), 1)
    info["free_gb"] = round(free_gb(pr.folder[:3]), 2)
    if log:
        log("solve %s: %s" % (pr.name, {k: v for k, v in info.items() if k != "folder"}))
    return info


def _solve_once(pr, mesh, new, timeout):
    """One run -> (ok, seconds, [solver processes ended by the watchdog])."""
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

    threading.Thread(target=watchdog, daemon=True).start()
    t = time.time()
    try:
        ok = bool(pr.p.Solve(bool(mesh), bool(new), True))
    finally:
        done.set()
    return ok, time.time() - t, killed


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
        import io
        import zipfile
        import openpyxl
        b = io.BytesIO()                              # Flow writes dates into docProps that openpyxl refuses
        with zipfile.ZipFile(path) as zi, zipfile.ZipFile(b, "w") as zo:
            for i in zi.namelist():
                d = zi.read(i)
                if i == "docProps/core.xml":
                    d = re.sub(rb"<dcterms:(created|modified)[^>]*>.*?</dcterms:\1>", b"", d, flags=re.S)
                zo.writestr(i, d)
        wb = openpyxl.load_workbook(b, data_only=True)
        for ws in wb.worksheets:
            out[ws.title] = [list(r) for r in ws.iter_rows(values_only=True)]
    else:
        import xlrd
        wb = xlrd.open_workbook(path)
        for sh in wb.sheets():
            out[sh.name] = [sh.row_values(i) for i in range(sh.nrows)]
    return out
