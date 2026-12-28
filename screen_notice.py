"""Tell the person at the PC when automation needs the real screen, mouse or keyboard.

    from screen_notice import takeover
    with takeover("Setting a goal in Flow Simulation"):
        ...            # the only place where real mouse / keyboard / foreground may be used

Shows "Do not touch until the process ends" with a countdown and then goes ahead at once (pass idle=20 to
wait first until the person has been off mouse and keyboard for 20 s), runs the block, gives back the previous
foreground window and cursor, and changes the popup to "You can keep using your PC". That second
message also appears when the block fails or this Python process dies. The popup takes the focus for a
moment when it appears.
"""
import contextlib, ctypes, os, subprocess, sys, tempfile, time
from ctypes import wintypes

u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
u32.GetForegroundWindow.restype = wintypes.HWND
u32.SetForegroundWindow.argtypes = [wintypes.HWND]
u32.IsWindow.argtypes = [wintypes.HWND]


def idle_seconds():
    class LII(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
    i = LII(ctypes.sizeof(LII), 0)
    u32.GetLastInputInfo(ctypes.byref(i))
    return ((k32.GetTickCount() - i.dwTime) & 0xFFFFFFFF) / 1000.0


_last = None      # popup process of the previous takeover


@contextlib.contextmanager
def takeover(reason="", idle=0, max_wait=1800, countdown=10, offscreen=False):
    """Raises TimeoutError, without touching anything, if the person stays busy for max_wait s."""
    global _last
    end = time.time() + max_wait
    while idle_seconds() < idle:
        if time.time() > end:
            raise TimeoutError("the PC is in use; screen not taken")
        time.sleep(1)
    if _last and _last.poll() is None:
        _last.kill()
    fd, flag = tempfile.mkstemp(prefix="swx_notice_")
    os.close(fd)
    _last = subprocess.Popen([sys.executable, os.path.abspath(__file__), flag, str(os.getpid()),
                              str(countdown), reason, "off" if offscreen else "on"],
                             creationflags=0x08000000)
    fg, pt = u32.GetForegroundWindow(), wintypes.POINT()
    try:
        t = time.time() + 15
        while not os.path.getsize(flag):          # the popup reports that it is showing
            if _last.poll() is not None or time.time() > t:
                raise RuntimeError("popup did not appear; screen not taken")
            time.sleep(0.1)
        time.sleep(countdown)
        fg = u32.GetForegroundWindow()
        u32.GetCursorPos(ctypes.byref(pt))
        yield
    finally:
        if pt.x or pt.y:
            u32.SetCursorPos(pt.x, pt.y)
        if fg and u32.IsWindow(fg):
            u32.SetForegroundWindow(fg)
        with contextlib.suppress(OSError):
            os.remove(flag)                       # the popup changes to "you can keep using"


def _popup(flag, parent, countdown, reason, where):
    import tkinter as tk
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    proc = k32.OpenProcess(0x00100000, False, int(parent))
    r = tk.Tk()
    r.overrideredirect(True)
    r.attributes("-topmost", True)
    head = tk.Label(r, font=("Segoe UI", 20, "bold"), fg="white")
    sub = tk.Label(r, font=("Segoe UI", 12), fg="white")
    head.pack(padx=40, pady=(18, 4))
    sub.pack(padx=40, pady=(0, 16))

    def paint(col, a, b):
        for w in (r, head, sub):
            w.configure(bg=col)
        head.configure(text=a)
        sub.configure(text=b)
        r.update_idletasks()
        x = -5000 if where == "off" else (r.winfo_screenwidth() - r.winfo_reqwidth()) // 2
        r.geometry("+%d+%d" % (x, 30))

    paint("#b3261e", "Do not touch until the process ends", "Starting in %s s. %s" % (countdown, reason))
    r.update()
    with open(flag, "w") as f:
        f.write("shown")
    left = [int(countdown)]

    def tick():
        if not os.path.exists(flag) or k32.WaitForSingleObject(proc, 0) == 0:
            with contextlib.suppress(OSError):
                os.remove(flag)
            paint("#1b6e3c", "Done. You can keep using your PC", "Click this message to close it")
            for w in (r, head, sub):
                w.bind("<Button-1>", lambda e: r.destroy())
            if where == "off":
                r.after(1500, r.destroy)
            return
        if left[0] > 0:
            left[0] -= 1
            sub.configure(text="Starting in %d s. %s" % (left[0], reason) if left[0] else reason or "Working")
            r.after(1000, tick)
        else:
            r.after(300, tick)
    r.after(1000, tick)
    r.mainloop()


if __name__ == "__main__":
    _popup(*sys.argv[1:6])
