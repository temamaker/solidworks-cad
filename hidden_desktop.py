"""Run a Python script (and the SOLIDWORKS it starts) on a Windows desktop that is never displayed.

    python hidden_desktop.py [-t SECONDS] script.py [args]        output of the script -> stdout, exit code passed on

Nothing appears on the user's screen: no splash, window, dialog, focus change, mouse or key. SOLIDWORKS stays open on
that desktop between calls, so EVERY script that talks to it must be started this way (COM also answers from the
normal desktop, but dialogs, window messages and pictures belong to the desktop of the caller). A SOLIDWORKS that
already runs on the normal desktop is not moved: quit it first. On a time-out the script goes on running and the exit
code is 124. PNGs: swx.snapshot() works there. Boxes that wait for an answer: python hidden_desktop.py --dialogs [Button]
"""
import os
import subprocess
import sys
import tempfile

NAME = "swx_hidden"


def run(argv, timeout=600):
    """Run `python argv...` on the hidden desktop -> (exit code, output). Exit code 124 = still running."""
    import win32con, win32event, win32file, win32process, win32security, win32service
    log = os.path.join(tempfile.gettempdir(), "swx_hidden_%d.log" % os.getpid())
    try:
        d = win32service.OpenDesktop(NAME, 0, True, win32con.GENERIC_ALL)
    except Exception:
        d = win32service.CreateDesktop(NAME, 0, win32con.GENERIC_ALL, win32security.SECURITY_ATTRIBUTES())
    sa = win32security.SECURITY_ATTRIBUTES()
    sa.bInheritHandle = True
    h = win32file.CreateFile(log, win32con.GENERIC_WRITE, 3, sa, win32con.CREATE_ALWAYS, 0, None)
    si = win32process.STARTUPINFO()
    si.lpDesktop = "WinSta0\\" + NAME
    si.dwFlags = win32process.STARTF_USESTDHANDLES
    si.hStdOutput = si.hStdError = h
    p = win32process.CreateProcess(None, subprocess.list2cmdline([sys.executable, "-u"] + list(argv)), None, None, True,
                                   win32con.CREATE_NO_WINDOW, dict(os.environ, PYTHONIOENCODING="utf-8"), os.getcwd(), si)
    h.Close()
    done = win32event.WaitForSingleObject(p[0], int(timeout * 1000)) == 0
    code = win32process.GetExitCodeProcess(p[0]) if done else 124
    with open(log, encoding="utf-8", errors="replace") as fh:
        out = fh.read()
    if done:
        os.remove(log)
    else:
        out += "\n[time-out: python process %d still runs, output goes on in %s]\n" % (p[2], log)
    d.CloseDesktop()                      # only this handle: the desktop lives as long as a process is on it
    return code, out


def dialogs(press=None):
    """[(title, [texts], [buttons])] of the message boxes of SOLIDWORKS on the CURRENT desktop; press='OK' clicks one."""
    import ctypes, win32gui, win32process
    from swx import sw_process
    p = sw_process()
    out, hs = [], []

    def text(h):
        b = ctypes.create_unicode_buffer(4000)
        ctypes.windll.user32.SendMessageTimeoutW(h, 0xD, 4000, b, 2, 1000, None)
        return b.value
    win32gui.EnumWindows(lambda h, _: hs.append(h), None)
    for h in hs:
        if not p or not win32gui.IsWindowVisible(h) or win32gui.GetClassName(h) != "#32770" \
                or win32process.GetWindowThreadProcessId(h)[1] != p[0]:
            continue
        cs, tx, bt = [], [], []
        win32gui.EnumChildWindows(h, lambda c, _: cs.append(c), None)
        for c in cs:
            t = text(c).replace("&", "")
            if win32gui.GetClassName(c) == "Button":
                bt.append((t, c))
            elif t:
                tx.append(t)
        if not bt:
            continue
        out.append((win32gui.GetWindowText(h), tx, [t for t, _ in bt]))
        for t, c in bt:
            if press and t.lower() == press.lower():
                win32gui.PostMessage(c, 0xF5, 0, 0)
    return out


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["--here"]:
        for x in dialogs(*a[1:2]):
            print(x)
        sys.exit()
    if a[:1] == ["--dialogs"]:
        a, t = [os.path.abspath(__file__), "--here"] + a[1:], 60
    else:
        t = 600
        if a[:1] == ["-t"]:
            t, a = float(a[1]), a[2:]
    if not a:
        sys.exit(__doc__)
    c, o = run(a, t)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    print(o, end="")
    sys.exit(c)
