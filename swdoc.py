"""Offline SOLIDWORKS API help lookup (decompiled .chm pages).

  python swdoc.py IFeatureManager FeatureCut4      # one member: parameters, syntax, remarks
  python swdoc.py IFeatureManager                  # list members of an interface
  python swdoc.py --enum swEndConditions_e         # enum members and values
  python swdoc.py --find fillet                    # page names containing a word (members, enums, examples)
  python swdoc.py --grep "collision detection"     # full-text regex search of page bodies (first call builds an index, ~1 min)
  python swdoc.py --page Create_Mates_Example_VB.htm   # print any page by file name (examples are VBA: translate)
The Simulation API (cworksapi.chm: ICosmosWorks, ICWStudy, ICWResults ..., swsXxx_e enums) is indexed
too - same commands: `swdoc.py ICWResults GetMinMaxStress`, `--enum swsStrengthUnit_e`, `--find Mesh_Control`.
Add --full to print the whole page instead of the trimmed view.
"""
import os, re, sys, html, glob

ROOT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "swx", "apidocs")
API = os.path.join(ROOT, "sldworksapi")
CONST = os.path.join(ROOT, "swconst")
PFX = "SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks."
CPFX = "SolidWorks.Interop.swconst~SolidWorks.Interop.swconst."
SIM = os.path.join(ROOT, "cworksapi")                 # Simulation API: interfaces AND enums in one help file
SPFX = "SolidWorks.Interop.cosworks~SolidWorks.Interop.cosworks."


def text_of(path):
    t = open(path, "rb").read().decode("utf-8", "replace")
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", t)
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|h\d|li|pre|td|th)>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    t = re.sub(r"[ \t\r\xa0]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t).strip()


def trim(t):
    """Drop navigation chrome and the VB/C++ duplicates of the syntax block."""
    i = t.find("Language Filter: C++/CLI")
    if i >= 0:
        t = t[i:].split("\n", 1)[-1]
    t = re.sub(r"(?s)Visual Basic \(Declaration\)\n.*?\nC#\n", "C#\n", t)
    t = re.sub(r"(?s)\nC\+\+/CLI\n.*?(?=\n ?(Parameters|Return Value|Example|Remarks|See Also|Members|Availability))", "\n", t)
    return t


def show(path, full, enum=False):
    t = text_of(path)
    if enum and not full:
        i = t.find("Members")
        t = t[i:] if i >= 0 else t
        t = re.sub(r"\n ?(sw\w+) ?\n ?(-?\d+|0x[0-9A-Fa-f]+)\b", r"\n\1 = \2", t)
        print(t)
        return
    print(t if full else trim(t))


def index():
    """One plain-text file of every API page, built on first use (about a minute), for fast --grep."""
    pages = []
    for d, name in ((API, "_index.txt"), (SIM, "_index_sim.txt")):
        p = os.path.join(ROOT, name)
        if not os.path.isdir(d):
            continue
        if not os.path.exists(p):
            with open(p, "w", encoding="utf-8") as out:
                for f in sorted(os.listdir(d)):
                    if f.lower().endswith((".htm", ".html")):
                        try:
                            out.write("\x00" + f + "\n" + text_of(os.path.join(d, f)) + "\n")
                        except OSError:
                            pass
        pages += open(p, encoding="utf-8").read().split("\x00")
    return pages


def ensure_docs():
    """First use on a machine: decompile the installed .chm help files into ROOT (about a minute)."""
    have = os.path.isdir(API) and len(os.listdir(API)) > 1000
    if have and os.path.isdir(SIM):
        return
    import shutil, subprocess, tempfile
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        from swx import SW_DIR
    except Exception:
        SW_DIR = r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS"
    tmp = tempfile.mkdtemp(prefix="swchm")          # hh.exe cannot handle spaces in paths
    print("building offline API help in", ROOT, "...", file=sys.stderr)
    for n in ("sldworksapi", "swconst", "sldworksapiprogguide", "cworksapi"):
        src = os.path.join(SW_DIR, "api", n + ".chm")
        if not os.path.exists(src) or (have and n != "cworksapi"):
            continue
        shutil.copy(src, tmp)
        out = os.path.join(tmp, n)
        os.makedirs(out, exist_ok=True)
        subprocess.run([os.path.join(os.environ["WINDIR"], "hh.exe"), "-decompile", out, os.path.join(tmp, n + ".chm")])
        os.makedirs(ROOT, exist_ok=True)
        dst = os.path.join(ROOT, n)
        if os.path.isdir(dst):
            shutil.rmtree(dst)
        shutil.move(out, dst)
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(SIM, exist_ok=True)                  # no Simulation help installed: do not retry every call
    if not os.path.isdir(API):
        raise SystemExit("could not build API help: no .chm files under %s\\api" % SW_DIR)


def main(a):
    ensure_docs()
    full = "--full" in a
    a = [x for x in a if x != "--full"]
    if not a:
        print(__doc__); return
    if a[0] == "--enum":
        p = os.path.join(CONST, CPFX + a[1] + ".html")
        if not os.path.exists(p):
            p = os.path.join(SIM, SPFX + a[1] + ".html")
        if not os.path.exists(p):
            c = [os.path.basename(x)[len(CPFX):-5] for x in glob.glob(os.path.join(CONST, CPFX + "*" + a[1] + "*.html"))]
            c += [os.path.basename(x)[len(SPFX):-5] for x in glob.glob(os.path.join(SIM, SPFX + "*" + a[1] + "*_e.html"))]
            print("no such enum; candidates:", c[:60]); return
        show(p, full, enum=True)
    elif a[0] == "--find":
        w = a[1].lower()
        for d, pf in ((API, PFX), (CONST, CPFX), (SIM, SPFX)):
            for f in sorted(os.listdir(d)):
                if w in f.lower() and "_members" not in f and "_methods" not in f and "_properties" not in f:
                    print(f[len(pf):] if f.startswith(pf) else f)
    elif a[0] == "--grep":
        rx = re.compile(a[1], re.I)
        n = 0
        for page in index():
            if rx.search(page):
                f = page.split("\n", 1)[0]
                print(f[len(PFX):] if f.startswith(PFX) else f[len(SPFX):] if f.startswith(SPFX) else f)
                n += 1
                if n >= 150:
                    print("... (truncated at 150)"); break
    elif a[0] == "--page":
        for d in (API, CONST, os.path.join(ROOT, "sldworksapiprogguide"), SIM):
            for cand in (a[1], PFX + a[1], CPFX + a[1], SPFX + a[1]):
                p = os.path.join(d, cand)
                if os.path.exists(p):
                    show(p, True); return
        print("not found")
    elif len(a) == 1:
        p = os.path.join(API, PFX + a[0] + "_members.html")
        if not os.path.exists(p):
            p = os.path.join(SIM, SPFX + a[0] + "_members.html")
        if os.path.exists(p):
            show(p, full)
        else:
            print("no such interface; try --find", a[0])
    else:
        p = os.path.join(API, PFX + a[0] + "~" + a[1] + ".html")
        if not os.path.exists(p):
            p = os.path.join(SIM, SPFX + a[0] + "~" + a[1] + ".html")
        if os.path.exists(p):
            show(p, full)
        else:
            c = [os.path.basename(x)[len(PFX):-5] for x in glob.glob(os.path.join(API, PFX + "*~" + a[1] + "*.html"))]
            c += [os.path.basename(x)[len(SPFX):-5] for x in glob.glob(os.path.join(SIM, SPFX + "*~" + a[1] + "*.html"))]
            print("not found; candidates:", c[:60])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main(sys.argv[1:])
