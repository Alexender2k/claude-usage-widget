# -*- coding: utf-8 -*-
"""
Claude Usage Widget — Win32 plumbing (no transcript / UI knowledge).

Window enumeration and raising, monitors + per-monitor DPI thread context,
verified window placement for the terminal grid, the per-pixel-alpha
layered window behind the mini gauge, the single-instance mutex, work-area
/ screen clamping and the HKCU Run autostart entry. Imported by
claude_usage_core; never imports it back.
"""
import os
import sys
import threading
import time
from pathlib import Path

def _enum_windows():
    """Visible top-level windows as (hwnd, pid, title)."""
    import ctypes
    user32 = ctypes.windll.user32
    wins = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                wins.append((hwnd, pid.value, buf.value))
        return True

    user32.EnumWindows(cb, 0)
    return wins


def _bring_to_front(hwnd, maximize=False):
    """Raise a window; with maximize=True also maximize it (SW_MAXIMIZE
    restores a minimized window on the way, so no separate SW_RESTORE)."""
    import ctypes
    user32 = ctypes.windll.user32
    if maximize:
        user32.ShowWindow(hwnd, 3)          # SW_MAXIMIZE
    elif user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)          # SW_RESTORE
    user32.SetForegroundWindow(hwnd)


def parse_hotkey(combo):
    """'ctrl+alt+g' -> (RegisterHotKey modifiers, virtual-key) or None.
    Modifiers: ctrl / alt / shift / win; key: a letter, a digit or f1-f24.
    MOD_NOREPEAT is always set so holding the combo fires once."""
    mods, vk = 0x4000, None
    MOD = {"alt": 1, "ctrl": 2, "control": 2, "shift": 4, "win": 8}
    for part in str(combo or "").lower().replace(" ", "").split("+"):
        if not part:
            continue
        if part in MOD:
            mods |= MOD[part]
        elif vk is not None:
            return None
        elif len(part) == 1 and part.isalnum() and part.isascii():
            vk = ord(part.upper())
        elif (part[:1] == "f" and part[1:].isdigit()
              and 1 <= int(part[1:]) <= 24):
            vk = 0x70 + int(part[1:]) - 1
        else:
            return None
    return (mods, vk) if vk is not None else None


class GlobalHotkey:
    """ONE system-wide hotkey (RegisterHotKey), serviced by its own
    message-loop thread — Tk never sees WM_HOTKEY, so it can't live on the
    UI thread. `callback` fires on every press (from the hotkey thread;
    marshal into Tk with root.after). set(combo) (re)registers on the fly;
    set("") disables. `status`: "off", "ok", or "error" (combo unparsable
    or already taken by another program)."""

    WM_APP_CHANGE = 0x8000 + 1

    def __init__(self, callback):
        self._cb = callback
        self._want = ""
        self._tid = None
        self._thread = None
        self.status = "off"

    def set(self, combo):
        self._want = (combo or "").strip()
        if self._thread and self._thread.is_alive() and self._tid:
            try:
                import ctypes
                ctypes.windll.user32.PostThreadMessageW(
                    self._tid, self.WM_APP_CHANGE, 0, 0)
            except Exception:
                pass
        elif os.name == "nt":
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def _run(self):
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        self._tid = k.GetCurrentThreadId()
        msg = wintypes.MSG()
        u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)   # create the queue
        while True:
            combo = self._want
            parsed = parse_hotkey(combo) if combo else None
            registered = False
            if parsed:
                registered = bool(u.RegisterHotKey(None, 1, *parsed))
                self.status = "ok" if registered else "error"
            else:
                self.status = "error" if combo else "off"
            try:
                while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == 0x0312:              # WM_HOTKEY
                        try:
                            self._cb()
                        except Exception:
                            pass
                    elif msg.message == self.WM_APP_CHANGE:
                        break                              # re-register
            finally:
                if registered:
                    u.UnregisterHotKey(None, 1)


_console_lock = threading.Lock()    # console attachment is process-wide


def set_console_title(pid, text):
    """Rename the TAB of the terminal hosting process `pid`: attach briefly
    to that process's console and SetConsoleTitleW — ConPTY forwards the
    title to the hosting terminal, which is what a Windows Terminal tab
    displays. (SetWindowText only changes the window caption: visible for
    classic conhost, invisible in WT's tab bar.) The console association is
    per-PROCESS, hence the lock; the widget is a GUI app with no console of
    its own, so detaching right after costs nothing."""
    import ctypes
    k = ctypes.windll.kernel32
    with _console_lock:
        try:
            k.FreeConsole()
            if not k.AttachConsole(int(pid)):
                return False
            try:
                return bool(k.SetConsoleTitleW(str(text)))
            finally:
                k.FreeConsole()
        except Exception:
            return False


def set_window_title(hwnd, text):
    """Rename a top-level window (what the terminal shows as its tab /
    caption). Claude Code takes the title back (its glyph + conversation
    name) whenever that session's state changes, so this is a "for now"
    rename — F8 just reapplies it."""
    import ctypes
    try:
        return bool(ctypes.windll.user32.SetWindowTextW(
            ctypes.c_void_p(hwnd), str(text)))
    except Exception:
        return False


def _window_title(hwnd):
    """Current title of a window ("" if gone)."""
    import ctypes
    try:
        user32 = ctypes.windll.user32
        n = user32.GetWindowTextLengthW(hwnd)
        if not n:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value
    except Exception:
        return ""


def _grid_api():
    """user32 / dwmapi with 64-bit-safe signatures for the grid calls."""
    import ctypes
    from ctypes import wintypes
    u, d = ctypes.windll.user32, ctypes.windll.dwmapi
    HWND = ctypes.c_void_p
    u.GetClassNameW.argtypes = [HWND, ctypes.c_wchar_p, ctypes.c_int]
    u.GetWindowRect.argtypes = [HWND, ctypes.POINTER(wintypes.RECT)]
    u.SetWindowPos.argtypes = [HWND, HWND, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.IsIconic.argtypes = [HWND]
    u.IsZoomed.argtypes = [HWND]
    u.ShowWindow.argtypes = [HWND, ctypes.c_int]
    u.MonitorFromWindow.argtypes = [HWND, wintypes.DWORD]
    u.MonitorFromWindow.restype = ctypes.c_void_p
    u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    d.DwmGetWindowAttribute.argtypes = [HWND, wintypes.DWORD, ctypes.c_void_p,
                                        wintypes.DWORD]
    return u, d


def _thread_dpi_v2():
    """Switch THIS thread to per-monitor-v2 DPI awareness (Win10 1607+).
    Returns the previous context to restore, or None if unsupported."""
    try:
        import ctypes
        u, _ = _grid_api()
        return u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        return None


def _thread_dpi_restore(prev):
    if prev:
        try:
            import ctypes
            ctypes.windll.user32.SetThreadDpiAwarenessContext(
                ctypes.c_void_p(prev))
        except Exception:
            pass


def list_monitors():
    """Monitors ordered left-to-right (then top-to-bottom) as dicts:
    {"name", "x", "y", "w", "h", "work": (l, t, r, b), "primary", "hmon"}.
    Measured under per-monitor DPI so sizes are physical pixels."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32

    class MI(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                    ("szDevice", wintypes.WCHAR * 32)]
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.POINTER(wintypes.RECT), ctypes.c_void_p)
    def cb(hmon, _hdc, _rc, _lp):
        mi = MI()
        mi.cbSize = ctypes.sizeof(mi)
        if u.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
            m, w = mi.rcMonitor, mi.rcWork
            out.append({"name": mi.szDevice.replace("\\\\.\\", ""),
                        "x": m.left, "y": m.top,
                        "w": m.right - m.left, "h": m.bottom - m.top,
                        "work": (w.left, w.top, w.right, w.bottom),
                        "primary": bool(mi.dwFlags & 1), "hmon": hmon})
        return 1
    prev = _thread_dpi_v2()
    try:
        u.EnumDisplayMonitors(None, None, cb, 0)
    finally:
        _thread_dpi_restore(prev)
    out.sort(key=lambda m: (m["x"], m["y"]))
    return out


def _win_class(u, hwnd):
    import ctypes
    buf = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _is_cloaked(d, hwnd):
    """DWMWA_CLOAKED: hidden by the shell, e.g. lives on another virtual
    desktop — visible-but-not-really, never move those."""
    import ctypes
    v = ctypes.c_int(0)
    return (d.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(v), 4) == 0
            and v.value != 0)


def _frame_of(u, d, hwnd):
    """(window rect, visible frame rect) as (l, t, r, b). The frame is DWM's
    extended-frame-bounds — the window minus its invisible resize border —
    falling back to the plain rect when DWM has nothing sensible."""
    import ctypes
    from ctypes import wintypes
    wr, er = wintypes.RECT(), wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(wr))
    w = (wr.left, wr.top, wr.right, wr.bottom)
    ok = d.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(er),
                                 ctypes.sizeof(er)) == 0
    if ok and er.right > er.left and er.bottom > er.top:
        return w, (er.left, er.top, er.right, er.bottom)
    return w, w


def _restore_if_needed(u, hwnd):
    """Restore a minimized/maximized window and WAIT until actually
    restored — restoring another process's window is async, and measuring a
    still-minimized one yields -32000 garbage. False when it refuses."""
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)                          # SW_RESTORE
        for _ in range(60):
            if not u.IsIconic(hwnd):
                break
            time.sleep(0.025)
        if u.IsIconic(hwnd):
            return False
        time.sleep(0.12)                               # let DWM settle
    elif u.IsZoomed(hwnd):
        u.ShowWindow(hwnd, 9)
        time.sleep(0.12)
    return True


def glide_all(u, d, items, cell_w, cell_h, mode="arc"):
    """The claudew "ninja flight", ported 1:1: every window glides to its
    cell CONCURRENTLY, each with a randomized stagger (i·55 ms, capped at
    900, + 0–90 ms) and duration (480–760 ms), easing easeInOutCubic. Mode
    "arc" bows each path sideways along its own randomized quadratic
    bezier (perpendicular offset, random side and size); "line" flies
    straight. Each window is resized to its final size ONCE up front (a
    single terminal reflow, lifted to the top), then only MOVED per frame
    (SWP_NOSIZE + async: cheap, ~100 fps loop). Windows closer than 8 px
    to their cell don't twitch. Purely cosmetic — _place_verified runs
    afterwards and remains the authority on placement.
    items: [(hwnd, target_x, target_y)] in physical pixels."""
    import random
    SWP_RESIZE = 0x0010 | 0x0040        # NOACTIVATE | SHOWWINDOW
    SWP_MOVE = 0x0001 | 0x0004 | 0x0010 | 0x4000   # NOSIZE NOZORDER
    flights = []                                   # NOACTIVATE ASYNCWINDOWPOS
    for i, (hwnd, tx, ty) in enumerate(items):
        if not _restore_if_needed(u, hwnd):
            continue
        wr, fr = _frame_of(u, d, hwnd)
        ml, mt = fr[0] - wr[0], fr[1] - wr[1]
        mr, mb = wr[2] - fr[2], wr[3] - fr[3]
        # one-time resize to the final size at the current spot, on top
        u.SetWindowPos(hwnd, None, wr[0], wr[1],
                       cell_w + ml + mr, cell_h + mt + mb, SWP_RESIZE)
        wr, fr = _frame_of(u, d, hwnd)
        sx, sy = float(fr[0]), float(fr[1])
        ml, mt = fr[0] - wr[0], fr[1] - wr[1]
        dx, dy = tx - sx, ty - sy
        dist = (dx * dx + dy * dy) ** 0.5
        if dist < 8:
            continue                    # already home: no flight, no twitch
        if mode == "arc":
            px, py = -dy / dist, dx / dist          # perpendicular unit
            amp = (min(170.0, dist * 0.28) * (0.5 + random.random())
                   * random.choice((1, -1)))
            cx, cy = px * amp, py * amp
        else:
            cx = cy = 0.0
        flights.append({"h": hwnd, "sx": sx, "sy": sy, "tx": tx, "ty": ty,
                        "ml": ml, "mt": mt, "cx": cx, "cy": cy,
                        "delay": min(i * 55, 900) + random.randint(0, 90),
                        "dur": 480 + random.randint(0, 280), "on": True})
    t0 = time.time()
    while any(f["on"] for f in flights):
        now = (time.time() - t0) * 1000.0
        for f in flights:
            if not f["on"]:
                continue
            p = (now - f["delay"]) / f["dur"]
            if p < 0:
                continue
            if p > 1:
                p = 1.0
            e = 4 * p * p * p if p < 0.5 else 1 - ((-2 * p + 2) ** 3) / 2
            uu = 1.0 - e
            mx = (f["sx"] + f["tx"]) / 2 + f["cx"]
            my = (f["sy"] + f["ty"]) / 2 + f["cy"]
            fx = uu * uu * f["sx"] + 2 * uu * e * mx + e * e * f["tx"]
            fy = uu * uu * f["sy"] + 2 * uu * e * my + e * e * f["ty"]
            u.SetWindowPos(f["h"], None, int(round(fx)) - f["ml"],
                           int(round(fy)) - f["mt"], 0, 0, SWP_MOVE)
            if p >= 1:
                f["on"] = False
        time.sleep(0.008)


def play_grid_fx(monitor, cells, count):
    """Fire-and-forget: spawn the claudew overlay show — a separate, hidden
    PowerShell/WPF process capped at 10% opacity — on the target monitor
    while the windows fly. `monitor` is {"x","y","w","h"}, `cells` is
    [(x, y, w, h)], both in physical pixels. The snap NEVER depends on it:
    any failure here is swallowed, and the show itself logs to
    %TEMP%/claude-widget-fx.log."""
    if os.name != "nt":
        return False
    try:
        import json
        import subprocess
        import tempfile
        tmp = Path(tempfile.gettempdir())
        (tmp / "claude-widget-fx.ps1").write_text(FX_SCRIPT,
                                                  encoding="utf-8-sig")
        payload = {"monitor": monitor,
                   "cells": [{"x": x, "y": y, "w": w, "h": h}
                             for x, y, w, h in cells],
                   "count": count}
        (tmp / "claude-widget-fx.json").write_text(json.dumps(payload),
                                                   encoding="utf-8")
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-File",
             str(tmp / "claude-widget-fx.ps1")],
            creationflags=0x08000000,               # CREATE_NO_WINDOW
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def _place_verified(u, d, hwnd, x, y, w, h):
    """Put the VISIBLE frame of hwnd at (x, y, w, h) and verify it landed,
    retrying with freshly measured margins. Minimized windows are restored
    and waited on first. Terminals snap their size to the character grid,
    so size gets a generous tolerance. Returns "" on success, else a short
    diagnosis."""
    if not _restore_if_needed(u, hwnd):
        return "refused to restore from minimized"
    flags = 0x0010 | 0x0040                            # NOACTIVATE | SHOWWINDOW
    pos_tol, size_tol = 8, 48
    for attempt in range(6):
        wr, fr = _frame_of(u, d, hwnd)
        ml, mt = fr[0] - wr[0], fr[1] - wr[1]
        mr, mb = wr[2] - fr[2], wr[3] - fr[3]
        u.SetWindowPos(hwnd, None, x - ml, y - mt, w + ml + mr, h + mt + mb,
                       flags)
        time.sleep(0.05 + attempt * 0.05)   # may rescale (DPI) / re-snap async
        wr, fr = _frame_of(u, d, hwnd)
        if (abs(fr[0] - x) <= pos_tol and abs(fr[1] - y) <= pos_tol
                and abs((fr[2] - fr[0]) - w) <= size_tol
                and abs((fr[3] - fr[1]) - h) <= size_tol):
            return ""
    _, fr = _frame_of(u, d, hwnd)
    return (f"stuck at {fr[0]},{fr[1]} {fr[2] - fr[0]}x{fr[3] - fr[1]}"
            f" (wanted {x},{y} {w}x{h})")


def grid_layout(n, area_w, area_h, gap=8, cols=0):
    """(cols, rows) for n windows. Auto mode scores every column count by
    how far the cell aspect is from ~2:1 (terminals like wide cells) plus a
    penalty per empty cell — works for any count and for portrait monitors."""
    import math
    if n <= 0:
        return 0, 0
    if cols > 0:
        c = min(int(cols), n)
        return c, math.ceil(n / c)
    best = None
    for c in range(1, n + 1):
        r = math.ceil(n / c)
        cw = (area_w - gap * (c + 1)) / c
        ch = (area_h - gap * (r + 1)) / r
        if cw < 50 or ch < 50:
            continue
        score = abs(math.log((cw / ch) / 2.0)) + 0.12 * (c * r - n)
        if best is None or score < best[0]:
            best = (score, c, r)
    if best:
        return best[1], best[2]
    c = math.ceil(math.sqrt(n))
    return c, math.ceil(n / c)


# ----------------------------------------------------------------------
#  AUTOSTART — HKCU\...\Run entry (no shortcut files, no COM)
# ----------------------------------------------------------------------

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "ClaudeUsageWidget"


def _autostart_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = Path(sys.executable).with_name("pythonw.exe")   # no console window
    exe = pyw if pyw.exists() else Path(sys.executable)
    return f'"{exe}" "{Path(__file__).resolve()}"'


def autostart_enabled():
    """The registry is the source of truth (never a config flag)."""
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
            winreg.QueryValueEx(k, _RUN_NAME)
        return True
    except Exception:
        return False


def set_autostart(on):
    """Add / remove the Run entry. Returns True when the registry now
    matches `on`, False if it refused (caller re-reads the real state)."""
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, _RUN_NAME, 0, winreg.REG_SZ,
                                  _autostart_command())
            else:
                try:
                    winreg.DeleteValue(k, _RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


# --- Windows layered-window plumbing (per-pixel alpha) ---
if os.name == "nt":
    import ctypes
    from ctypes import wintypes as _wt, c_void_p as _vp, POINTER as _PTR, byref as _byref

    _u32, _g32 = ctypes.windll.user32, ctypes.windll.gdi32
    _GWL_EXSTYLE, _WS_EX_LAYERED, _WS_EX_TOOLWINDOW = -20, 0x80000, 0x80
    _ULW_ALPHA, _AC_SRC_OVER, _AC_SRC_ALPHA = 0x02, 0x00, 0x01

    class _BLEND(ctypes.Structure):
        _fields_ = [("BlendOp", ctypes.c_byte), ("BlendFlags", ctypes.c_byte),
                    ("SourceConstantAlpha", ctypes.c_byte),
                    ("AlphaFormat", ctypes.c_byte)]

    class _BMIH(ctypes.Structure):
        _fields_ = [("biSize", _wt.DWORD), ("biWidth", _wt.LONG),
                    ("biHeight", _wt.LONG), ("biPlanes", _wt.WORD),
                    ("biBitCount", _wt.WORD), ("biCompression", _wt.DWORD),
                    ("biSizeImage", _wt.DWORD), ("biXPPM", _wt.LONG),
                    ("biYPPM", _wt.LONG), ("biClrUsed", _wt.DWORD),
                    ("biClrImportant", _wt.DWORD)]

    _u32.GetDC.restype = _wt.HDC
    _u32.GetDC.argtypes = [_wt.HWND]
    _u32.ReleaseDC.argtypes = [_wt.HWND, _wt.HDC]
    _g32.CreateCompatibleDC.restype = _wt.HDC
    _g32.CreateCompatibleDC.argtypes = [_wt.HDC]
    _g32.CreateDIBSection.restype = _wt.HBITMAP
    _g32.CreateDIBSection.argtypes = [_wt.HDC, _vp, _wt.UINT, _PTR(_vp),
                                      _wt.HANDLE, _wt.DWORD]
    _g32.SelectObject.restype = _wt.HGDIOBJ
    _g32.SelectObject.argtypes = [_wt.HDC, _wt.HGDIOBJ]
    _g32.DeleteObject.argtypes = [_wt.HGDIOBJ]
    _g32.DeleteDC.argtypes = [_wt.HDC]
    _u32.UpdateLayeredWindow.argtypes = [_wt.HWND, _wt.HDC, _vp, _vp, _wt.HDC,
                                         _vp, _wt.DWORD, _vp, _wt.DWORD]
    _u32.UpdateLayeredWindow.restype = _wt.BOOL
    _glp = getattr(_u32, "GetWindowLongPtrW", _u32.GetWindowLongW)
    _slp = getattr(_u32, "SetWindowLongPtrW", _u32.SetWindowLongW)
    _glp.restype = ctypes.c_longlong
    _glp.argtypes = [_wt.HWND, ctypes.c_int]
    _slp.restype = ctypes.c_longlong
    _slp.argtypes = [_wt.HWND, ctypes.c_int, ctypes.c_longlong]

    def _layered_init(hwnd):
        st = _glp(hwnd, _GWL_EXSTYLE)
        _slp(hwnd, _GWL_EXSTYLE, st | _WS_EX_LAYERED | _WS_EX_TOOLWINDOW)

    def _layered_blit(hwnd, im, alpha=255):
        """Push an RGBA image onto a layered window. Every GDI handle is
        checked and released in reverse order — CreateDIBSection can return
        NULL under GDI/memory pressure, and an unchecked memmove(NULL, ...)
        is a hard access violation that can kill the whole process."""
        from PIL import Image, ImageChops
        w, h = im.size
        r, g, b, a = im.split()
        bgra = Image.merge("RGBA", (ImageChops.multiply(b, a),
                                    ImageChops.multiply(g, a),
                                    ImageChops.multiply(r, a), a)).tobytes()
        sdc = _u32.GetDC(0)
        if not sdc:
            return
        mdc = None
        hbmp = None
        old = None
        try:
            mdc = _g32.CreateCompatibleDC(sdc)
            if not mdc:
                return
            bmi = _BMIH()
            bmi.biSize = ctypes.sizeof(bmi)
            bmi.biWidth, bmi.biHeight = w, -h
            bmi.biPlanes, bmi.biBitCount, bmi.biCompression = 1, 32, 0
            ppv = _vp()
            hbmp = _g32.CreateDIBSection(mdc, _byref(bmi), 0, _byref(ppv),
                                         None, 0)
            if not hbmp or not ppv.value:
                return
            ctypes.memmove(ppv, bgra, len(bgra))
            old = _g32.SelectObject(mdc, hbmp)
            size, src = _wt.SIZE(w, h), _wt.POINT(0, 0)
            bl = _BLEND(_AC_SRC_OVER, 0, max(0, min(255, int(alpha))),
                        _AC_SRC_ALPHA)
            _u32.UpdateLayeredWindow(hwnd, sdc, None, _byref(size), mdc,
                                     _byref(src), 0, _byref(bl), _ULW_ALPHA)
        finally:
            if old:
                _g32.SelectObject(mdc, old)
            if hbmp:
                _g32.DeleteObject(hbmp)
            if mdc:
                _g32.DeleteDC(mdc)
            _u32.ReleaseDC(0, sdc)
else:                                   # keep the UI importable elsewhere
    def _layered_init(hwnd):
        pass

    def _layered_blit(hwnd, im, alpha=255):
        pass


_mutex_handle = None    # keep the handle alive for the process lifetime


def _acquire_single_instance():
    """Named-mutex guard: a second copy would fight over the config files,
    double every toast and show two tray icons. Returns False if another
    instance already runs (best effort — never blocks startup on failure)."""
    global _mutex_handle
    if os.name != "nt":
        return True
    try:
        import ctypes
        _mutex_handle = ctypes.windll.kernel32.CreateMutexW(
            None, False, "Local\\ClaudeUsageWidget")
        if ctypes.windll.kernel32.GetLastError() == 183:   # ERROR_ALREADY_EXISTS
            try:    # raise the existing instance's window instead
                hwnd = ctypes.windll.user32.FindWindowW(None, "Claude Usage")
                if hwnd:
                    ctypes.windll.user32.ShowWindow(hwnd, 9)   # SW_RESTORE
                    ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
            return False
    except Exception:
        pass
    return True


def _work_area_for(hwnd):
    """(left, top, right, bottom) of the WORK AREA (excludes the taskbar) of
    the monitor hosting hwnd — so toasts/mini-widget land on the monitor the
    app lives on, not always on the primary one."""
    if os.name != "nt" or not hwnd:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        mon = ctypes.windll.user32.MonitorFromWindow(hwnd, 2)  # DEFAULTTONEAREST

        class _MI(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD),
                        ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]
        mi = _MI()
        mi.cbSize = ctypes.sizeof(_MI)
        if ctypes.windll.user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            r = mi.rcWork
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


def _clamp_to_screen(x, y, w, h, margin=60):
    """Keep at least `margin` px of a window inside the virtual desktop —
    saved coordinates can point at a monitor that no longer exists, and a
    borderless window parked off-screen is unrecoverable by mouse."""
    try:
        x, y = int(x), int(y)
    except (TypeError, ValueError):
        return 100, 100
    if os.name != "nt":
        return x, y
    try:
        import ctypes
        u = ctypes.windll.user32
        vx, vy = u.GetSystemMetrics(76), u.GetSystemMetrics(77)
        vw, vh = u.GetSystemMetrics(78), u.GetSystemMetrics(79)
        if vw and vh:
            x = max(vx - w + margin, min(x, vx + vw - margin))
            y = max(vy, min(y, vy + vh - margin))
    except Exception:
        pass
    return x, y





# The overlay show (see play_grid_fx). Kept verbatim from the claudew-fx
# port; written to %TEMP% at runtime and run by powershell.exe.
FX_SCRIPT = r'''<#
claude-widget-fx.ps1 - the show (claudew-fx.ps1, verbatim). A ~3s full-monitor overlay animation played while
claudew snaps terminals: dark vignette, a big spinning Claude asterisk in
Claude orange, a light sweep, and the actual grid cells glowing in exactly
where the windows land. The overlay is click-through, steals no focus, sits
topmost, then fades away and the process exits.

Spawned by the Claude Usage Widget, which writes the geometry to %TEMP%\claude-widget-fx.json:
  { monitor: {x,y,w,h}, cells: [{x,y,w,h},...], count: N }   (physical pixels)

Purely decorative: any error is written to %TEMP%\claude-widget-fx.log and the
process exits quietly - the snap itself never depends on this script.
#>
param(
    [string]$Data = (Join-Path $env:TEMP 'claude-widget-fx.json'),
    [double]$MaxOpacity = 0.50   # whole-show opacity cap: lines clearly visible
)

$ErrorActionPreference = 'Stop'
$logFile = Join-Path $env:TEMP 'claude-widget-fx.log'
Remove-Item $logFile -ErrorAction SilentlyContinue

try {
    Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase, System.Xaml, System.Drawing

    if (-not ('FxNative' -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class FxNative
{
    [DllImport("user32.dll", EntryPoint="GetWindowLongPtrW")] public static extern IntPtr GetWindowLongPtr(IntPtr hWnd, int idx);
    [DllImport("user32.dll", EntryPoint="SetWindowLongPtrW")] public static extern IntPtr SetWindowLongPtr(IntPtr hWnd, int idx, IntPtr val);
    [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr after, int x, int y, int cx, int cy, uint flags);
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] public struct MSLLHOOKSTRUCT { public POINT pt; public uint mouseData, flags, time; public IntPtr dwExtraInfo; }

    public delegate IntPtr HookProc(int nCode, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] static extern IntPtr SetWindowsHookExW(int id, HookProc fn, IntPtr hMod, uint tid);
    [DllImport("user32.dll")] static extern bool UnhookWindowsHookEx(IntPtr hhk);
    [DllImport("user32.dll")] static extern IntPtr CallNextHookEx(IntPtr hhk, int nCode, IntPtr wParam, IntPtr lParam);
    [DllImport("kernel32.dll")] static extern IntPtr GetModuleHandleW(string name);

    // Low-level mouse hook: sets ClickedInRect on any button-down inside the
    // watched rectangle, no matter how brief the click. A state poll can miss
    // fast clicks entirely; the hook sees every event. The callback delegate
    // is kept in a static so the GC can't collect it out from under the hook.
    static IntPtr hook = IntPtr.Zero;
    static HookProc keepAlive;
    static int rl, rt, rr, rb;
    public static volatile bool ClickedInRect = false;
    public static volatile int LastX, LastY;   // where the dismissing click landed

    public static void WatchClicks(int l, int t, int r, int b)
    {
        rl = l; rt = t; rr = r; rb = b;
        keepAlive = Callback;
        hook = SetWindowsHookExW(14 /*WH_MOUSE_LL*/, keepAlive, GetModuleHandleW(null), 0);
    }

    static IntPtr Callback(int nCode, IntPtr wParam, IntPtr lParam)
    {
        if (nCode >= 0)
        {
            int msg = wParam.ToInt32();
            if (msg == 0x0201 || msg == 0x0204 || msg == 0x0207)   // L/R/M down
            {
                MSLLHOOKSTRUCT d = (MSLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(MSLLHOOKSTRUCT));
                if (d.pt.X >= rl && d.pt.X < rr && d.pt.Y >= rt && d.pt.Y < rb)
                {
                    LastX = d.pt.X; LastY = d.pt.Y;
                    ClickedInRect = true;
                }
            }
        }
        return CallNextHookEx(hook, nCode, wParam, lParam);
    }

    public static void StopWatch()
    {
        if (hook != IntPtr.Zero) { UnhookWindowsHookEx(hook); hook = IntPtr.Zero; }
    }
}
"@
    }

    $cfg = Get-Content $Data -Raw | ConvertFrom-Json

    # The json is physical pixels, but WPF works in DIPs - and on a MIXED-DPI
    # setup a system-DPI-aware overlay gets bitmap-stretched by the OS on any
    # monitor whose scale differs from the system one, landing the cell lines
    # (and the asterisk) visibly off. Fix: make THIS thread per-monitor-v2
    # BEFORE the window is created (the window inherits the context), lay
    # everything out in raw PHYSICAL pixels, pin the window to the monitor's
    # physical rect, and compensate WPF's own DIP transform with one
    # canvas-level scale measured after layout. Fallback (pre-1607 Windows):
    # the old system-DPI conversion.
    $pm = $false
    try {
        $pm = [FxNative]::SetThreadDpiAwarenessContext([IntPtr](-4)) -ne [IntPtr]::Zero
    } catch { $pm = $false }
    if ($pm) {
        $scale = 1.0
    } else {
        $gfx = [System.Drawing.Graphics]::FromHwnd([IntPtr]::Zero)
        $scale = $gfx.DpiX / 96.0
        $gfx.Dispose()
    }

    $W = $cfg.monitor.w / $scale
    $H = $cfg.monitor.h / $scale

    $orange = [System.Windows.Media.Color]::FromRgb(217, 119, 87)    # Claude orange
    $cream  = [System.Windows.Media.Color]::FromRgb(240, 238, 230)
    $orangeBrush = New-Object System.Windows.Media.SolidColorBrush $orange
    $creamBrush  = New-Object System.Windows.Media.SolidColorBrush $cream

    function New-Anim([double]$from, [double]$to, [int]$beginMs, [int]$durMs, $ease) {
        $a = New-Object System.Windows.Media.Animation.DoubleAnimation
        $a.From = $from; $a.To = $to
        $a.BeginTime = [TimeSpan]::FromMilliseconds($beginMs)
        $a.Duration = [System.Windows.Duration][TimeSpan]::FromMilliseconds($durMs)
        if ($ease) { $a.EasingFunction = $ease }
        $a
    }
    function Ease-OutBack([double]$amp) {
        $e = New-Object System.Windows.Media.Animation.BackEase
        $e.EasingMode = 'EaseOut'; $e.Amplitude = $amp; $e
    }
    # One keyframe animation for a property's WHOLE life (in -> hold -> out).
    # Never call BeginAnimation twice on the same property: the second call
    # REPLACES the first immediately, cancelling the fade-in entirely.
    function New-KeyAnim([object[]]$frames) {
        $a = New-Object System.Windows.Media.Animation.DoubleAnimationUsingKeyFrames
        foreach ($f in $frames) {
            $kt = [System.Windows.Media.Animation.KeyTime]::FromTimeSpan([TimeSpan]::FromMilliseconds($f[0]))
            if ($f.Count -ge 3 -and $f[2]) {
                $kf = New-Object System.Windows.Media.Animation.EasingDoubleKeyFrame ([double]$f[1]), $kt, $f[2]
            } else {
                $kf = New-Object System.Windows.Media.Animation.EasingDoubleKeyFrame ([double]$f[1]), $kt
            }
            [void]$a.KeyFrames.Add($kf)
        }
        $a
    }
    function Ease-InOut {
        $e = New-Object System.Windows.Media.Animation.CubicEase
        $e.EasingMode = 'EaseInOut'; $e
    }

    # --- window: borderless, transparent, topmost, no focus, click-through ---
    $win = New-Object System.Windows.Window
    $win.WindowStyle = 'None'
    $win.AllowsTransparency = $true
    $win.Background = [System.Windows.Media.Brushes]::Transparent
    $win.Topmost = $true
    $win.ShowInTaskbar = $false
    $win.ShowActivated = $false
    $win.Focusable = $false
    $win.ResizeMode = 'NoResize'
    $win.Opacity = $MaxOpacity
    $win.Left = $cfg.monitor.x / $scale
    $win.Top  = $cfg.monitor.y / $scale
    $win.Width = $W
    $win.Height = $H

    $win.add_SourceInitialized({
        $hwnd = (New-Object System.Windows.Interop.WindowInteropHelper($win)).Handle
        $ex = [long][FxNative]::GetWindowLongPtr($hwnd, -20)   # GWL_EXSTYLE
        # WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        [void][FxNative]::SetWindowLongPtr($hwnd, -20, [IntPtr]($ex -bor 0x20 -bor 0x80000 -bor 0x8000000 -bor 0x80))
        if ($pm) {
            # exact physical coverage of the target monitor - the window is
            # per-monitor-v2, so these coordinates are not virtualized.
            # SWP_NOZORDER | SWP_NOACTIVATE
            [void][FxNative]::SetWindowPos($hwnd, [IntPtr]::Zero,
                [int]$cfg.monitor.x, [int]$cfg.monitor.y,
                [int]$cfg.monitor.w, [int]$cfg.monitor.h, 0x0004 -bor 0x0010)
        }
    })

    $canvas = New-Object System.Windows.Controls.Canvas
    $win.Content = $canvas

    # --- backdrop vignette ---------------------------------------------------
    $backdrop = New-Object System.Windows.Shapes.Rectangle
    $backdrop.Width = $W; $backdrop.Height = $H
    $backdrop.Fill = [System.Windows.Media.Brushes]::Black
    $backdrop.Opacity = 0
    [void]$canvas.Children.Add($backdrop)

    # --- light sweep ---------------------------------------------------------
    $sweep = New-Object System.Windows.Shapes.Rectangle
    $sweep.Width = 280; $sweep.Height = $H
    $gb = New-Object System.Windows.Media.LinearGradientBrush
    $gb.StartPoint = New-Object System.Windows.Point 0, 0.5
    $gb.EndPoint   = New-Object System.Windows.Point 1, 0.5
    [void]$gb.GradientStops.Add((New-Object System.Windows.Media.GradientStop ([System.Windows.Media.Color]::FromArgb(0,   217, 119, 87)), 0.0))
    [void]$gb.GradientStops.Add((New-Object System.Windows.Media.GradientStop ([System.Windows.Media.Color]::FromArgb(90,  217, 119, 87)), 0.5))
    [void]$gb.GradientStops.Add((New-Object System.Windows.Media.GradientStop ([System.Windows.Media.Color]::FromArgb(0,   217, 119, 87)), 1.0))
    $sweep.Fill = $gb
    [System.Windows.Controls.Canvas]::SetLeft($sweep, -300)
    [System.Windows.Controls.Canvas]::SetTop($sweep, 0)
    [void]$canvas.Children.Add($sweep)

    # --- grid cells, glowing in where the windows land -----------------------
    $cellEls = @()
    $ci = 0
    foreach ($cell in $cfg.cells) {
        $b = New-Object System.Windows.Controls.Border
        $b.Width  = $cell.w / $scale
        $b.Height = $cell.h / $scale
        $b.CornerRadius = New-Object System.Windows.CornerRadius 12
        $b.BorderThickness = New-Object System.Windows.Thickness 2
        $b.BorderBrush = $orangeBrush
        $b.Background = New-Object System.Windows.Media.SolidColorBrush ([System.Windows.Media.Color]::FromArgb(16, 217, 119, 87))
        $b.Opacity = 0
        $b.RenderTransformOrigin = New-Object System.Windows.Point 0.5, 0.5
        $st = New-Object System.Windows.Media.ScaleTransform 0.85, 0.85
        $b.RenderTransform = $st
        if ($cfg.count -le 16) {
            $fx = New-Object System.Windows.Media.Effects.DropShadowEffect
            $fx.Color = $orange; $fx.BlurRadius = 26; $fx.ShadowDepth = 0; $fx.Opacity = 0.8
            $b.Effect = $fx
        }
        [System.Windows.Controls.Canvas]::SetLeft($b, ($cell.x - $cfg.monitor.x) / $scale)
        [System.Windows.Controls.Canvas]::SetTop($b,  ($cell.y - $cfg.monitor.y) / $scale)
        [void]$canvas.Children.Add($b)
        $cellEls += [pscustomobject]@{ El = $b; St = $st; Delay = 650 + $ci * 70 }
        $ci++
    }

    # --- the big spinning asterisk -------------------------------------------
    $glyph = New-Object System.Windows.Controls.TextBlock
    $glyph.Text = [string][char]0x2733
    $glyph.FontFamily = New-Object System.Windows.Media.FontFamily 'Segoe UI Symbol'
    $glyph.FontSize = [math]::Min($W, $H) * 0.30
    $glyph.Foreground = $orangeBrush
    $glyph.Opacity = 0
    $gfxEff = New-Object System.Windows.Media.Effects.DropShadowEffect
    $gfxEff.Color = $orange; $gfxEff.BlurRadius = 45; $gfxEff.ShadowDepth = 0; $gfxEff.Opacity = 0.9
    $glyph.Effect = $gfxEff
    $glyph.Measure((New-Object System.Windows.Size ([double]::PositiveInfinity), ([double]::PositiveInfinity)))
    $glyph.RenderTransformOrigin = New-Object System.Windows.Point 0.5, 0.5
    $rot = New-Object System.Windows.Media.RotateTransform 0
    $gsc = New-Object System.Windows.Media.ScaleTransform 0, 0
    $tg = New-Object System.Windows.Media.TransformGroup
    [void]$tg.Children.Add($gsc); [void]$tg.Children.Add($rot)
    $glyph.RenderTransform = $tg
    [System.Windows.Controls.Canvas]::SetLeft($glyph, ($W - $glyph.DesiredSize.Width) / 2)
    [System.Windows.Controls.Canvas]::SetTop($glyph, ($H - $glyph.DesiredSize.Height) / 2)
    [void]$canvas.Children.Add($glyph)

    # --- choreography --------------------------------------------------------
    $win.add_ContentRendered({
        if ($pm -and $win.ActualWidth -gt 0) {
            # canvas coordinates are physical pixels; WPF may measure the
            # window in different DIPs - one uniform scale maps 1:1
            $k = $win.ActualWidth / $W
            if ([math]::Abs($k - 1) -gt 0.001) {
                $canvas.RenderTransform = New-Object System.Windows.Media.ScaleTransform $k, $k
            }
        }
        $backdrop.BeginAnimation([System.Windows.UIElement]::OpacityProperty, (New-Anim 0 0.32 0 350 $null))

        $sweep.BeginAnimation([System.Windows.Controls.Canvas]::LeftProperty, (New-Anim -300 ($W + 60) 80 900 (Ease-InOut)))
        $sweep.BeginAnimation([System.Windows.UIElement]::OpacityProperty, (New-Anim 1 0 820 240 $null))

        # glyph: pop in and spin; it never fades - it EXPLODES (float/explode
        # driver below). Each property gets ONE animation for its whole life.
        $glyph.BeginAnimation([System.Windows.UIElement]::OpacityProperty, (New-KeyAnim @(
            @(0, 0), @(120, 0), @(360, 1))))
        $gsc.BeginAnimation([System.Windows.Media.ScaleTransform]::ScaleXProperty, (New-KeyAnim @(
            @(0, 0), @(120, 0), @(640, 1, (Ease-OutBack 0.7)))))
        $gsc.BeginAnimation([System.Windows.Media.ScaleTransform]::ScaleYProperty, (New-KeyAnim @(
            @(0, 0), @(120, 0), @(640, 1, (Ease-OutBack 0.7)))))
        $rot.BeginAnimation([System.Windows.Media.RotateTransform]::AngleProperty, (New-Anim 0 320 120 5200 (Ease-InOut)))

        foreach ($ce in $cellEls) {
            $ce.El.BeginAnimation([System.Windows.UIElement]::OpacityProperty, (New-Anim 0 1 $ce.Delay 320 $null))
            $ce.St.BeginAnimation([System.Windows.Media.ScaleTransform]::ScaleXProperty, (New-Anim 0.85 1 $ce.Delay 380 (Ease-OutBack 0.5)))
            $ce.St.BeginAnimation([System.Windows.Media.ScaleTransform]::ScaleYProperty, (New-Anim 0.85 1 $ce.Delay 380 (Ease-OutBack 0.5)))
        }

        # the leftover overlay (backdrop + cells) slips away after the blast
        $win.BeginAnimation([System.Windows.UIElement]::OpacityProperty, (New-Anim $MaxOpacity 0 5900 450 $null))

        $script:animT0 = [Environment]::TickCount   # clock for the float/explode driver
    })

    $closeTimer = New-Object System.Windows.Threading.DispatcherTimer
    $closeTimer.Interval = [TimeSpan]::FromMilliseconds(6400)
    $closeTimer.add_Tick({ $closeTimer.Stop(); $floatTimer.Stop(); $win.Close() })
    $closeTimer.Start()

    # --- float + explosion driver --------------------------------------------
    # The glyph drifts around the whole monitor on a randomized Lissajous path
    # (new curve every run; amplitude ramps up from the center so there is no
    # jump), then detonates at a random moment: ~18 pieces - mini asterisks
    # and shards - fly out radially with spin, gravity and individual burnout.
    $prnd = New-Object System.Random
    $gw = $glyph.DesiredSize.Width
    $gh = $glyph.DesiredSize.Height
    $script:fp = @{
        cx = $W / 2; cy = $H / 2
        Ax = [math]::Max(0, $W / 2 - $gw / 2 - 40)
        Ay = [math]::Max(0, $H / 2 - $gh / 2 - 40)
        w1 = 0.35 + $prnd.NextDouble() * 0.4
        w2 = 0.35 + $prnd.NextDouble() * 0.4
        p2 = $prnd.NextDouble() * 6.283
        floatStart = 700
        expAt = 4500 + $prnd.Next(700)
    }
    $script:animT0 = 0
    $script:exploded = $false
    $script:pieces = @()
    $floatTimer = New-Object System.Windows.Threading.DispatcherTimer
    $floatTimer.Interval = [TimeSpan]::FromMilliseconds(15)
    $floatTimer.add_Tick({
        if ($script:animT0 -eq 0) { return }
        $t = [Environment]::TickCount - $script:animT0

        if (-not $script:exploded) {
            $gx = $script:fp.cx; $gy = $script:fp.cy
            if ($t -ge $script:fp.floatStart) {
                $ft = ($t - $script:fp.floatStart) / 1000.0
                $ramp = [math]::Min(1.0, ($t - $script:fp.floatStart) / 1600.0)
                $gx = $script:fp.cx + $script:fp.Ax * $ramp * [math]::Sin($script:fp.w1 * $ft)
                $gy = $script:fp.cy + $script:fp.Ay * $ramp * [math]::Sin($script:fp.w2 * $ft + $script:fp.p2)
            }
            [System.Windows.Controls.Canvas]::SetLeft($glyph, $gx - $gw / 2)
            [System.Windows.Controls.Canvas]::SetTop($glyph, $gy - $gh / 2)

            if ($t -ge $script:fp.expAt) {
                $script:exploded = $true
                $glyph.Visibility = 'Collapsed'
                for ($i = 0; $i -lt 18; $i++) {
                    if ($i % 3 -eq 2) {
                        $el = New-Object System.Windows.Shapes.Rectangle
                        $el.Width = 8 + $prnd.Next(14); $el.Height = 8 + $prnd.Next(14)
                        $el.RadiusX = 2; $el.RadiusY = 2
                        $el.Fill = $orangeBrush
                    } else {
                        $el = New-Object System.Windows.Controls.TextBlock
                        $el.Text = [string][char]0x2733
                        $el.FontSize = 16 + $prnd.Next(30)
                        $el.Foreground = $orangeBrush
                    }
                    $el.RenderTransformOrigin = New-Object System.Windows.Point 0.5, 0.5
                    $tr = New-Object System.Windows.Media.RotateTransform 0
                    $el.RenderTransform = $tr
                    $px = $gx + $prnd.Next(-30, 31); $py = $gy + $prnd.Next(-30, 31)
                    [System.Windows.Controls.Canvas]::SetLeft($el, $px)
                    [System.Windows.Controls.Canvas]::SetTop($el, $py)
                    [void]$canvas.Children.Add($el)
                    $ang = $prnd.NextDouble() * 6.283
                    $spd = 260 + $prnd.NextDouble() * 620
                    $script:pieces += @{
                        El = $el; Tr = $tr
                        X = $px; Y = $py
                        VX = [math]::Cos($ang) * $spd
                        VY = [math]::Sin($ang) * $spd - 120   # slight upward bias
                        VR = ($prnd.NextDouble() * 1440) - 720
                        Rot = 0
                        Fade = 0.8 + $prnd.NextDouble() * 0.6
                    }
                }
            }
        } else {
            $dt = 0.015
            foreach ($p in $script:pieces) {
                if ($p.El.Opacity -le 0) { continue }
                $p.X += $p.VX * $dt
                $p.Y += $p.VY * $dt
                $p.VY += 900 * $dt   # gravity
                $p.Rot += $p.VR * $dt
                $p.Tr.Angle = $p.Rot
                $p.El.Opacity = [math]::Max(0, $p.El.Opacity - $dt / $p.Fade)
                [System.Windows.Controls.Canvas]::SetLeft($p.El, $p.X)
                [System.Windows.Controls.Canvas]::SetTop($p.El, $p.Y)
            }
        }
    })
    $floatTimer.Start()

    # Click-to-dismiss: the overlay is click-through, so it can't get clicks
    # itself - a low-level mouse hook flags any click inside the target
    # monitor (and only that monitor), and the show dies within one 30ms
    # tick. The click itself still goes through to whatever was clicked.
    [FxNative]::WatchClicks($cfg.monitor.x, $cfg.monitor.y,
        $cfg.monitor.x + $cfg.monitor.w, $cfg.monitor.y + $cfg.monitor.h)
    $dismissTimer = New-Object System.Windows.Threading.DispatcherTimer
    $dismissTimer.Interval = [TimeSpan]::FromMilliseconds(30)
    $script:dismissed = $false
    $dismissTimer.add_Tick({
        if ([FxNative]::ClickedInRect) {
            $script:dismissed = $true
            $floatTimer.Stop()
            try {
                ("dismissed by click at {0},{1} (watched rect {2},{3}-{4},{5})" -f `
                    [FxNative]::LastX, [FxNative]::LastY, $cfg.monitor.x, $cfg.monitor.y,
                    ($cfg.monitor.x + $cfg.monitor.w), ($cfg.monitor.y + $cfg.monitor.h)) |
                    Set-Content -Path (Join-Path $env:TEMP 'claude-widget-fx-dismiss.log')
            } catch { }
            $dismissTimer.Stop()
            $closeTimer.Stop()
            $win.Close()
        }
    })
    $dismissTimer.Start()

    [void]$win.ShowDialog()
    [FxNative]::StopWatch()
    # exit 2 = dismissed by a click in the target monitor, 0 = played out
    if ($script:dismissed) { exit 2 } else { exit 0 }
}
catch {
    try { $_ | Out-String | Set-Content -Path $logFile } catch { }
    exit 1
}
'''
