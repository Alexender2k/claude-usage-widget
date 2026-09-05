# -*- coding: utf-8 -*-
"""
Claude Usage Widget v4 — floating desktop dashboard for Windows
Shows your Claude Code usage (Pro/Max subscription).

Data sources:
  1. OFFICIAL : Anthropic OAuth usage endpoint (same data as /usage)
  2. LOCAL    : %USERPROFILE%\\.claude\\projects\\**\\*.jsonl
  3. ccusage  : optional extended 7-day view (requires Node.js)

Config file lives NEXT TO this script/exe: claude_widget_config.json
  "language": "en" (default) / "fr" / "de" / "it" / "es" / "ro"

Run :  double-click (with Python installed)  or  pythonw claude_usage_widget.pyw
Test:  python claude_usage_widget.pyw --stats
Grid:  python claude_usage_widget.pyw --grid [--monitor N]
       [--glide off|line|arc] [--fx|--no-fx] [--dry-run]
       (snap every Claude Code terminal into a grid — same as ▦ / F7)

Source layout (the three files must stay together; the exe bundles them):
  claude_usage_widget.pyw  - Tk UI + entry point (this file)
  claude_usage_core.py     - config, i18n, data sources, parsing, stats
  claude_usage_win32.py    - Win32 plumbing (windows, monitors, grid moves)
"""

import json
import os
import sys
import time
import threading
import webbrowser
from datetime import datetime

from claude_usage_core import (APP_VERSION, CLAUDE_DIR, CMD_MONITOR,
    _terminal_ctx,
    CMD_STATUSLINE, KOFI_URL, REFRESH_SECONDS, STATUSPAGE_REFRESH,
    STATUSPAGE_URL, STATUS_POLL_SECONDS, THEMES, _dow, _icon_path,
    _official_cache, _status_cache, compute_stats, fetch_ccusage_daily,
    fetch_claude_status, find_terminal_hwnd, fmt_time_left, fmt_tok,
    grid_terminals, load_config, read_session_registry,
    recent_session_files, save_config, save_entries_cache,
    session_env, login_info, session_info, session_status, tr)
from claude_usage_win32 import (_acquire_single_instance, _bring_to_front,
    _clamp_to_screen, _layered_blit, _layered_init, _window_title,
    _work_area_for, set_console_title, set_window_title, GlobalHotkey,
    autostart_enabled, list_monitors, set_autostart)

# Live palette (mutated by apply_theme_globals). The rest of the UI reads these.
BG = BG_CARD = FG = FG_DIM = ACCENT = GOOD = WARN = BAD = ORANGE = None
BAR = FOOTER_FG = CLOSE_FG = TIP_BG = TOAST_BG = None
ST_COLOR = {}
ST_LABEL = {"thinking": "st_thinking", "needs_you": "st_needs",
            "answered": "st_answered", "standby": "st_standby",
            "closed": "st_closed", "shell": "st_shell"}
FONT = "Segoe UI"
MONO = "Consolas"


def apply_theme_globals(t):
    """Point the live palette globals at theme dict `t`."""
    global BG, BG_CARD, FG, FG_DIM, ACCENT, GOOD, WARN, BAD, ORANGE
    global BAR, FOOTER_FG, CLOSE_FG, TIP_BG, TOAST_BG, ST_COLOR
    BG, BG_CARD, FG, FG_DIM = t["bg"], t["card"], t["fg"], t["dim"]
    ACCENT, GOOD, WARN, BAD, ORANGE = (t["accent"], t["good"], t["warn"],
                                       t["bad"], t["orange"])
    BAR, FOOTER_FG, CLOSE_FG = t["bar"], t["footer"], t["close"]
    TIP_BG, TOAST_BG = t["tip"], t["toast"]
    ST_COLOR = {"thinking": t["blue"], "needs_you": t["bad"],
                "answered": t["good"], "standby": t["orange"],
                "closed": t["closed"], "shell": t["orange"]}


apply_theme_globals(THEMES[0])


def pct_color(pct):
    return GOOD if pct < 60 else WARN if pct < 85 else BAD


# ----------------------------------------------------------------------
#  MINI WIDGET — small always-on-top desktop gauge (Windows layered window)
# ----------------------------------------------------------------------
#  Smooth shape edges over any desktop: paint an antialiased RGBA face with
#  Pillow (supersampled) and present it through a per-pixel-alpha layered
#  window (UpdateLayeredWindow) — NOT a 1-bit window mask (that jaggies the
#  ring, GOTCHA #1). Recolorable glyphs (pin/×/status) are vector-drawn.

WIDGET_BASE = 168          # logical diameter at scale 1.0
_font_cache = {}


def _wfont(bold, size):
    key = (bold, int(size))
    if key not in _font_cache:
        path = ("C:/Windows/Fonts/segoeuib.ttf" if bold
                else "C:/Windows/Fonts/segoeui.ttf")
        try:
            from PIL import ImageFont
            _font_cache[key] = ImageFont.truetype(path, int(size))
        except Exception:
            from PIL import ImageFont
            _font_cache[key] = ImageFont.load_default()
    return _font_cache[key]


def _rgba(hexstr, a=255):
    h = hexstr.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def _grad_stops():
    """Gradient stops from the ACTIVE theme (good->warn->orange->bad), so the
    mini gauge follows F6 theme switches and stays readable on the light
    Daylight palette instead of using hardcoded Charcoal colors."""
    return [(0.00, _rgba(GOOD)[:3]), (0.45, _rgba(WARN)[:3]),
            (0.75, _rgba(ORANGE)[:3]), (1.00, _rgba(BAD)[:3])]


def _grad_color(v, lo, hi):
    """Solid green up to `lo`; a smooth green->yellow->orange->red gradient
    between `lo` and `hi`; solid red from `hi` upward."""
    stops = _grad_stops()
    fr = 0.0 if hi <= lo else max(0.0, min(1.0, (v - lo) / (hi - lo)))
    for i in range(len(stops) - 1):
        f0, c0 = stops[i]
        f1, c1 = stops[i + 1]
        if fr <= f1:
            t = 0.0 if f1 == f0 else (fr - f0) / (f1 - f0)
            return tuple(int(c0[k] + (c1[k] - c0[k]) * t)
                         for k in range(3)) + (255,)
    return stops[-1][1] + (255,)


def render_widget_face(D, pct5, pct7, view, status_col, pinned, lo, hi):
    """Return (PIL RGBA image DxD, regions). regions: control hit-boxes in
    final pixel coords for click dispatch. The rings always show the 5-hour
    (outer) and 7-day (inner) windows; `view` decides the CENTER content —
    {"pct": big value, "mid": ("clock", "1h 37m") | ("text", label),
    "bottom": (prebuilt text, pct-for-color | None)} — so a right-click can
    cycle the face through 5h / Fable / 7d without touching the rings."""
    from PIL import Image, ImageDraw
    S = 4
    big = D * S
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cx = big / 2
    center = view.get("pct")
    col = _grad_color(center, lo, hi) if center is not None else _rgba(FG_DIM)
    col5 = _grad_color(pct5, lo, hi) if pct5 is not None else _rgba(FG_DIM)
    face = _rgba(BG_CARD)
    face_dk = _rgba(BG)
    track = _rgba(BAR)
    fg, dim = _rgba(FG), _rgba(FG_DIM)
    NUM = _wfont(True, big * 0.30)
    PCT = _wfont(True, big * 0.15)
    SEMI = _wfont(True, big * 0.085)
    SM = _wfont(False, big * 0.078)
    CHIP = _wfont(True, big * 0.072)
    # face + ring + border
    d.ellipse([0, 0, big, big], fill=face_dk)
    m = big * 0.045
    d.ellipse([m, m, big - m, big - m], fill=face)
    rr, w = big * 0.43, int(big * 0.052)
    d.arc([cx - rr, cx - rr, cx + rr, cx + rr], 0, 360, fill=track, width=w)
    if pct5:
        d.arc([cx - rr, cx - rr, cx + rr, cx + rr], -90,
              -90 + 360 * min(pct5, 100) / 100, fill=col5, width=w)
    # inner ring: the 7-DAY fill (outer ring stays the 5-hour window), same
    # threshold-driven gradient as the rest of the gauge
    col7 = _grad_color(pct7, lo, hi) if pct7 is not None else dim
    rr2, w2 = big * 0.365, int(big * 0.034)
    d.arc([cx - rr2, cx - rr2, cx + rr2, cx + rr2], 0, 360,
          fill=track, width=w2)
    if pct7:
        d.arc([cx - rr2, cx - rr2, cx + rr2, cx + rr2], -90,
              -90 + 360 * min(pct7, 100) / 100, fill=col7, width=w2)
    d.ellipse([m / 2, m / 2, big - m / 2, big - m / 2], outline=col,
              width=int(big * 0.012))
    # status chip
    cw, ch, cy = big * 0.30, big * 0.125, big * 0.175
    sc = (status_col + (255,)) if status_col and len(status_col) == 3 else \
        (status_col or _rgba(FG_DIM))
    d.rounded_rectangle([cx - cw / 2, cy - ch / 2, cx + cw / 2, cy + ch / 2],
                        radius=ch / 2, fill=_rgba(BAR))
    dot = ch * 0.17
    dx = cx - cw / 2 + ch * 0.45
    d.ellipse([dx - dot, cy - dot, dx + dot, cy + dot], fill=sc)
    bb = d.textbbox((0, 0), "Claude", font=CHIP)
    d.text((dx + dot + big * 0.012, cy - (bb[3] - bb[1]) / 2 - bb[1]),
           "Claude", font=CHIP, fill=fg)
    # controls UP TOP flanking the space under the chip (pin left, ✕ right),
    # so the values can sit lower and the bottom arc stays clean
    by, off, pr = big * 0.285, big * 0.20, big * 0.032
    pc = col if pinned else dim
    box = [cx - off - pr, by - pr, cx - off + pr, by + pr]
    if pinned:
        d.ellipse(box, fill=pc)
    else:
        d.ellipse(box, outline=pc, width=max(1, int(S)))
    xr, xx = pr * 0.95, cx + off
    d.line([xx - xr, by - xr, xx + xr, by + xr], fill=dim, width=max(1, int(S)))
    d.line([xx - xr, by + xr, xx + xr, by - xr], fill=dim, width=max(1, int(S)))
    # three values, shifted down to breathe now that the controls moved up
    cy_big, cy_time, cy_7d = big * 0.465, big * 0.63, big * 0.755
    # big primary + unit (vertically centered on cy_big)
    s = f"{int(round(center))}" if center is not None else "—"
    bbn = d.textbbox((0, 0), s, font=NUM)
    nw, nh = bbn[2] - bbn[0], bbn[3] - bbn[1]
    bbp = d.textbbox((0, 0), "%", font=PCT)
    pw = bbp[2] - bbp[0]
    gap = big * 0.015
    x0 = cx - (nw + gap + pw) / 2
    ntop = cy_big - nh / 2
    d.text((x0 - bbn[0], ntop - bbn[1]), s, font=NUM, fill=col)
    if center is not None:
        d.text((x0 + nw + gap - bbp[0], ntop + nh - (bbp[3] - bbp[1]) - bbp[1]),
               "%", font=PCT, fill=col)
    # middle line, centered on cy_time: clock + time-left, or a plain label
    kind, txt = view.get("mid") or ("text", "")
    bbt = d.textbbox((0, 0), txt, font=SEMI)
    tw, th = bbt[2] - bbt[0], bbt[3] - bbt[1]
    if kind == "clock":
        cr = big * 0.028
        start = cx - (tw + cr * 2 + big * 0.018) / 2
        lw = max(1, int(S * 0.9))
        ccx, ccy = start + cr, cy_time
        d.ellipse([ccx - cr, ccy - cr, ccx + cr, ccy + cr], outline=dim,
                  width=lw)
        d.line([ccx, ccy, ccx, ccy - cr * 0.55], fill=dim, width=lw)
        d.line([ccx, ccy, ccx + cr * 0.5, ccy], fill=dim, width=lw)
        d.text((start + cr * 2 + big * 0.018 - bbt[0],
                cy_time - th / 2 - bbt[1]), txt, font=SEMI, fill=dim)
    else:
        d.text((cx - tw / 2 - bbt[0], cy_time - th / 2 - bbt[1]),
               txt, font=SEMI, fill=dim)
    # bottom line: prebuilt text, colored by its own value when it has one
    s7, bp = view.get("bottom") or ("", None)
    colb = _grad_color(bp, lo, hi) if bp is not None else dim
    bb7 = d.textbbox((0, 0), s7, font=SM)
    d.text((cx - (bb7[2] - bb7[0]) / 2, cy_7d - (bb7[3] - bb7[1]) / 2 - bb7[1]),
           s7, font=SM, fill=colb)
    out = im.resize((D, D), Image.LANCZOS)
    regions = {"pin": (D * 0.5 - 0.20 * D, D * 0.285, D * 0.07),
               "close": (D * 0.5 + 0.20 * D, D * 0.285, D * 0.07),
               "chip": (D * 0.35, D * 0.115, D * 0.65, D * 0.24)}
    return out, regions


def run_ui():
    import tkinter as tk

    if not _acquire_single_instance():
        return

    # DPI awareness BEFORE creating any window: otherwise DWM renders at
    # 96 DPI and bitmap-stretches the whole UI (blurry at 125/150% scaling,
    # the Windows 11 laptop default). System-DPI aware (1) is the sweet spot
    # for tkinter — per-monitor would need WM_DPICHANGED handling Tk lacks.
    if os.name == "nt":
        try:
            import ctypes
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    cfg = load_config()
    # apply the saved theme BEFORE building widgets, so they're born correct
    cfg["theme"] = max(0, min(int(cfg.get("theme", 0) or 0), len(THEMES) - 1))
    apply_theme_globals(THEMES[cfg["theme"]])
    # mini-widget shared state (see the controller further down)
    mini = {"win": None, "shown": False, "status_hex": None,
            "scale": float(cfg.get("widget_scale", 1.0) or 1.0),
            "pct5": None, "pct7": None, "view_data": None,
            "regions": {}, "drag": None}
    last_stats = {"st": None}   # most recent compute_stats(), for the widget
    root = tk.Tk()
    root.title("Claude Usage")
    root.overrideredirect(True)
    root.configure(bg=BG)
    root.attributes("-topmost", cfg["always_on_top"])
    try:
        root.attributes("-alpha", cfg.get("opacity", 0.96))
    except Exception:
        pass
    cfg["x"], cfg["y"] = _clamp_to_screen(cfg["x"], cfg["y"], 312, 400)
    root.geometry(f"+{cfg['x']}+{cfg['y']}")

    # ---------- icon + taskbar presence ----------
    icon = _icon_path()
    if icon:
        try:
            root.iconbitmap(default=str(icon))
        except Exception:
            pass

    def apply_taskbar(show):
        """overrideredirect windows are hidden from the Windows taskbar;
        toggle WS_EX_APPWINDOW so the widget (and its icon) show up there."""
        if os.name != "nt":
            return
        try:
            import ctypes
            # own identity -> taskbar uses OUR icon, not pythonw's
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "ClaudeUsageWidget")
            GWL_EXSTYLE, WS_EX_APPWINDOW, WS_EX_TOOLWINDOW = -20, 0x40000, 0x80
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if show:
                style = (style & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
            else:
                style = (style & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
            root.withdraw()
            root.after(10, root.deiconify)
        except Exception:
            pass

    def enable_taskbar():
        apply_taskbar(cfg.get("show_in_taskbar", True))

    # pixel dimensions scale with the real DPI (fonts are point-based and
    # scale on their own once the process is DPI-aware)
    try:
        UI = max(1.0, root.winfo_fpixels("1i") / 96.0)
    except Exception:
        UI = 1.0
    W, pad = int(312 * UI), int(12 * UI)
    BARH = max(2, int(7 * UI))

    drag = {"x": 0, "y": 0}
    # focus_force: borderless windows never get keyboard focus on their own,
    # and without it the <Escape> binding would never fire
    root.bind("<Button-1>", lambda e: (root.focus_force(), drag.update(
        x=e.x_root - root.winfo_x(), y=e.y_root - root.winfo_y())))
    root.bind("<B1-Motion>", lambda e: root.geometry(
        f"+{e.x_root - drag['x']}+{e.y_root - drag['y']}"))

    def on_release(_):
        nx, ny = root.winfo_x(), root.winfo_y()
        if (cfg.get("x"), cfg.get("y")) != (nx, ny):    # plain clicks skip I/O
            cfg["x"], cfg["y"] = nx, ny
            save_config_debounced()
    root.bind("<ButtonRelease-1>", on_release)

    header = tk.Frame(root, bg=BG)
    header.pack(fill="x", padx=pad, pady=(10, 4))
    tk.Label(header, text="✳ Claude Usage", bg=BG, fg=ACCENT,
             font=(FONT, 11, "bold")).pack(side="left")

    # ---------- Claude status dot (status.claude.com) ----------
    status_dot = tk.Label(header, text="●", bg=BG, fg=FG_DIM,
                          font=(FONT, 11), cursor="hand2")
    status_dot.pack(side="left", padx=(6, 0))
    status_info = {"label": tr("stat_unknown"), "incident": None, "tip": None}

    def open_status_page(_=None):
        try:
            webbrowser.open(STATUSPAGE_URL)
        except Exception:
            pass
    status_dot.bind("<Button-1>", lambda e: (open_status_page(), "break")[1])

    def status_tip_show(_=None):
        if status_info["tip"] is not None:
            return
        txt = f"Claude Code · {status_info['label']}"
        if status_info["incident"]:
            txt += f"\n⚠ {status_info['incident']}"
        txt += f"\n{STATUSPAGE_URL}"
        tip = tk.Toplevel(root)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(tip, text=txt, bg=TIP_BG, fg=FG, font=(FONT, 8),
                 justify="left", padx=8, pady=5, wraplength=int(260 * UI)).pack()
        tip.update_idletasks()
        tip.geometry(f"+{status_dot.winfo_rootx()}"
                     f"+{status_dot.winfo_rooty() + 22}")
        status_info["tip"] = tip

    def status_tip_hide(_=None):
        if status_info["tip"] is not None:
            try:
                status_info["tip"].destroy()
            except Exception:
                pass
            status_info["tip"] = None
    status_dot.bind("<Enter>", status_tip_show)
    status_dot.bind("<Leave>", status_tip_hide)

    def apply_status(data, err):
        if not cfg.get("status_indicator", True):
            status_dot.pack_forget()
            return
        if not status_dot.winfo_ismapped():
            status_dot.pack(side="left", padx=(6, 0))
        if not data:
            col = FG_DIM
            status_info.update(label=tr("stat_unknown"), incident=None)
        else:
            col = {"green": GOOD, "yellow": WARN, "orange": ORANGE,
                   "red": BAD}.get(data["color"], FG_DIM)
            status_info.update(label=data["label"], incident=data["incident"])
        status_dot.config(fg=col)
        mini["status_hex"] = col                 # feed the mini-widget chip
        if mini["shown"]:
            mini_render()
        if status_info["tip"] is not None:      # refresh an open tooltip
            status_tip_hide()
            status_tip_show()

    def fetch_status_async():
        def work():
            data, err = fetch_claude_status()
            try:
                root.after(0, lambda: apply_status(data, err))
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def poll_status_page():
        # single self-rescheduling loop started once at startup; it keeps
        # ticking whether enabled or not, so toggling never spawns a 2nd loop
        if cfg.get("status_indicator", True):
            fetch_status_async()
        else:
            apply_status(None, "")
        root.after(STATUSPAGE_REFRESH * 1000, poll_status_page)

    def mkbtn(txt, cmd, fg=FG_DIM, size=11):
        b = tk.Label(header, text=txt, bg=BG, fg=fg, font=(FONT, size),
                     cursor="hand2")
        b.bind("<Button-1>", lambda e: (cmd(), "break")[1])
        b.pack(side="right", padx=3)
        return b

    # ---------- tray icon: ESC hides the window, monitoring keeps running ----
    tray = {"icon": None}

    def show_window():
        def _do():
            root.deiconify()
            root.attributes("-topmost", cfg["always_on_top"])
            root.lift()
            enable_taskbar()
        try:
            root.after(0, _do)
        except Exception:
            pass    # tray click before mainloop / after destroy — drop it

    def hide_to_tray(_=None):
        if tray["icon"]:        # never hide without a way back
            root.withdraw()

    def minimize_window():
        # minimize to the taskbar; restore via its taskbar button or the tray.
        # overrideredirect windows can't iconify normally, so use ShowWindow.
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
            ctypes.windll.user32.ShowWindow(hwnd, 6)   # SW_MINIMIZE
        except Exception:
            try:
                root.iconify()
            except Exception:
                pass

    def quit_app():
        def _do():
            if save_timer["id"] is not None:    # flush a pending debounced save
                try:
                    root.after_cancel(save_timer["id"])
                except Exception:
                    pass
                save_timer["id"] = None
                save_config(cfg)
            try:
                if tray["icon"]:
                    tray["icon"].stop()
            except Exception:
                pass
            try:
                save_entries_cache(force=True)   # cold starts stay instant
            except Exception:
                pass
            root.destroy()
        try:
            root.after(0, _do)
        except Exception:
            # Tk is gone (Exit clicked after mainloop died): stop the tray
            # icon directly from this thread and hard-exit as a last resort
            try:
                if tray["icon"]:
                    tray["icon"].stop()
            except Exception:
                pass
            os._exit(0)

    def setup_tray():
        try:
            import pystray
            from PIL import Image, ImageDraw
            icon_file = _icon_path()
            if icon_file:
                img = Image.open(icon_file)
            else:
                img = Image.new("RGB", (64, 64), BG)
                ImageDraw.Draw(img).ellipse((8, 8, 56, 56), fill=ACCENT)
            # "Grid terminals" submenu: default settings first, then one
            # entry per monitor (numbered left-to-right like the settings)
            grid_items = [pystray.MenuItem(
                "▦ " + tr("tray_grid"), lambda icon, item: grid_now())]

            def grid_action(i):
                # pystray only accepts 0-2 argument callables: no `i=i`
                # default-arg trick, so bind the monitor with a closure
                return lambda icon, item: grid_now(i)
            try:
                for i, m in enumerate(list_monitors(), 1):
                    grid_items.append(pystray.MenuItem(
                        tr("tray_grid_mon", m=i) + f"  ({m['w']}×{m['h']})",
                        grid_action(i)))
            except Exception:
                pass
            menu = pystray.Menu(
                pystray.MenuItem(tr("tray_show"),
                                 lambda icon, item: show_window(),
                                 default=True),
                pystray.MenuItem(tr("tray_grid"), pystray.Menu(*grid_items)),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(tr("tray_exit"),
                                 lambda icon, item: quit_app()))
            ic = pystray.Icon("ClaudeUsageWidget", img, "Claude Usage Widget",
                              menu)
            tray["icon"] = ic
            ic.run_detached()
        except Exception:
            tray["icon"] = None

    def on_escape(_=None):
        if info_pop["win"] is not None:         # an open /status panel first
            close_session_info()
        else:
            hide_to_tray()
    root.bind("<Escape>", on_escape)

    # ---------- themes: F6 cycles, recolors the live widget tree ----------
    def apply_theme_live(old, new):
        cmap = {old[k]: new[k] for k in old if k != "name"}
        apply_theme_globals(new)
        opts = ("background", "foreground", "activebackground",
                "activeforeground", "selectcolor", "troughcolor",
                "highlightbackground", "highlightcolor",
                "insertbackground", "selectbackground", "selectforeground",
                "buttonbackground")

        def walk(w):
            for opt in opts:
                try:
                    cur = str(w.cget(opt))
                except Exception:
                    continue
                if cur in cmap:
                    try:
                        w.configure(**{opt: cmap[cur]})
                    except Exception:
                        pass
            for c in w.winfo_children():
                walk(c)
        walk(root)                       # winfo_children includes Toplevels

    def cycle_theme(_=None):
        old_i = max(0, min(int(cfg.get("theme", 0) or 0), len(THEMES) - 1))
        new_i = (old_i + 1) % len(THEMES)
        cfg["theme"] = new_i
        save_config(cfg)
        apply_theme_live(THEMES[old_i], THEMES[new_i])
        mini_render()       # the layered gauge repaints from the new palette
        show_toast(tr("settings_title"),
                   tr("theme_changed", name=THEMES[new_i]["name"]), ACCENT)

    root.bind("<F5>", lambda e: refresh(manual=True))
    root.bind("<F6>", cycle_theme)

    # ---------- terminal grid (▦ / F7 / tray) ----------
    grid_state = {"busy": False}

    def grid_now(monitor=None):
        """Snap every Claude Code terminal into a grid on a worker thread
        (restore-and-wait + verified moves take up to a few seconds); the
        verified summary lands as a toast and in the footer."""
        if grid_state["busy"]:
            set_footer(tr("grid_busy"))
            return
        grid_state["busy"] = True
        mon = (int(cfg.get("grid_monitor", 0) or 0) if monitor is None
               else int(monitor))
        cols = int(cfg.get("grid_cols", 0) or 0)
        gap = int(cfg.get("grid_gap", 8))
        glide = str(cfg.get("grid_glide", "off"))
        fx = bool(cfg.get("grid_fx"))
        st = last_stats["st"] or {}
        files = [s["file"] for s in (st.get("sessions") or [])]
        files += [s["file"] for s in (st.get("idle_sessions") or [])
                  if s.get("status") != "closed"]
        try:
            import ctypes
            anchor = ctypes.windll.user32.GetParent(root.winfo_id())
        except Exception:
            anchor = None

        def work():
            res = grid_terminals(mon, cols, gap, files, anchor,
                                 glide=glide, fx=fx)

            def done():
                grid_state["busy"] = False
                err = res["error"]
                if err == "none":
                    msg, col = tr("grid_none"), WARN
                elif isinstance(err, tuple):
                    msg, col = tr("grid_nomon", m=err[1], n=err[2]), BAD
                elif err:
                    msg, col = f"{tr('error')}: {err}", BAD
                elif res["failed"]:
                    msg = tr("grid_partial", ok=res["ok"], n=res["n"],
                             t="; ".join(f[0][:24] for f in res["failed"]))
                    col = WARN
                else:
                    msg = tr("grid_done", n=res["n"], c=res["cols"],
                             r=res["rows"], m=res["monitor"])
                    col = GOOD
                set_footer(msg)
                show_toast(tr("grid_title"), msg, col)
            try:
                root.after(0, done)
            except Exception:                # Tk gone mid-grid
                grid_state["busy"] = False
        threading.Thread(target=work, daemon=True).start()

    root.bind("<F7>", lambda e: grid_now())

    def rename_terminals(_=None):
        """F8: set every live session terminal's window title to its
        PROJECT FOLDER name. One shot, reapplyable — Claude Code takes the
        title back (glyph + conversation name) when that session's state
        next changes. Runs on a worker: the window sweep must never stall
        a keypress."""
        st = last_stats["st"] or {}
        rows_ = [s_ for s_ in (st.get("sessions") or [])
                 + [i_ for i_ in (st.get("idle_sessions") or [])
                    if i_.get("status") != "closed"]
                 if s_.get("folder")]
        sess_total = len(st.get("sessions") or [])

        def work():
            try:
                ctx = _terminal_ctx()
            except Exception:
                ctx = None
            done, seen = 0, set()
            for s_ in rows_:
                ok = False
                # the session registry pid reaches the session's CONSOLE, so
                # the actual WT tab gets renamed — one tab per session, even
                # when several tabs share a window
                if s_.get("pid"):
                    ok = set_console_title(s_["pid"], s_["folder"])
                try:
                    h = find_terminal_hwnd(s_["file"], ctx)
                except Exception:
                    h = None
                if h and h not in seen:
                    # caption too: classic conhost shows only this, and for
                    # WT it fixes the taskbar / Alt-Tab label
                    if set_window_title(h, s_["folder"]) and not ok:
                        ok = True
                    seen.add(h)
                if ok:
                    done += 1

            def report():
                msg = tr("rename_done", n=done) if done else tr("grid_none")
                set_footer(msg)
                show_toast(tr("sess_card", n=sess_total).split(" ·")[0],
                           msg, ACCENT if done else WARN)
            try:
                root.after(0, report)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()
    root.bind("<F8>", rename_terminals)

    # global hotkey -> grid, from anywhere (a terminal, the desktop...).
    # The callback arrives on the hotkey thread; marshal into Tk. grid_now
    # is its own guard (grid_busy) against a held / repeated combo.
    def _hotkey_fired():
        try:
            root.after(0, grid_now)
        except Exception:
            pass
    grid_hotkey = GlobalHotkey(_hotkey_fired)
    if cfg.get("grid_hotkey"):
        grid_hotkey.set(cfg["grid_hotkey"])

    def session_label(s_):
        """Row label per the F3 mode: the AI conversation title (what the
        terminal title shows) or the project folder; each falls back."""
        if cfg.get("session_label", "title") == "folder":
            return s_.get("folder") or s_.get("title") or s_["project"][:22]
        return s_.get("title") or s_.get("folder") or s_["project"][:22]

    def toggle_session_label(_=None):
        cfg["session_label"] = ("folder" if cfg.get("session_label", "title")
                                == "title" else "title")
        save_config(cfg)
        update_sessions_card()
        show_toast(tr("sess_card", n=len(sess_state["active"])).split(" ·")[0],
                   tr("label_mode", m=tr("label_folders")
                      if cfg["session_label"] == "folder"
                      else tr("label_titles")), ACCENT)
    root.bind("<F3>", toggle_session_label)

    def toggle_dot_mode(_=None):
        """F4: the dot in front of a session shows its STATUS (default) or
        its IDENTITY — the session's own /color (auto-assigned when it has
        none, remembered while idle and across restarts)."""
        cfg["dot_mode"] = ("identity" if cfg.get("dot_mode", "status")
                           == "status" else "status")
        save_config(cfg)
        update_sessions_card()
        show_toast(tr("sess_card", n=len(sess_state["active"])).split(" ·")[0],
                   tr("dot_mode", m=tr("dot_identity")
                      if cfg["dot_mode"] == "identity" else tr("dot_status")),
                   ACCENT)
    root.bind("<F4>", toggle_dot_mode)

    # ---------- mini desktop widget ----------
    def mini_diam():
        return max(int(110 * UI), int(WIDGET_BASE * mini["scale"] * UI))

    def mini_render():
        if not (mini["shown"] and mini["win"] and mini["win"].winfo_exists()):
            return
        D = mini_diam()
        sh = mini["status_hex"]
        # memo: the refresh and the status poll both call this even when
        # nothing changed — skip the supersampled PIL render + blit unless
        # some input differs (mini_show resets the key to force a paint)
        vd = mini.get("view_data") or {"pct": mini["pct5"],
                                       "mid": ("clock", "—"),
                                       "bottom": ("7D  —", None)}
        key = (D, mini["pct5"], mini["pct7"], vd.get("pct"), vd.get("mid"),
               vd.get("bottom"), sh,
               cfg.get("widget_pinned", True), cfg.get("widget_lo"),
               cfg.get("widget_hi"), cfg.get("theme"), cfg.get("opacity"))
        if key == mini.get("last_key"):
            return
        sc = None
        if sh:
            try:
                sc = _rgba(sh)[:3]
            except Exception:
                sc = None
        try:        # a PIL/render failure must never kill the caller's loop
            img, regions = render_widget_face(
                D, mini["pct5"], mini["pct7"], vd, sc,
                cfg.get("widget_pinned", True),
                int(cfg.get("widget_lo", 60)), int(cfg.get("widget_hi", 85)))
        except Exception:
            return
        mini["regions"] = regions
        try:
            _layered_blit(mini["win"].winfo_id(), img,
                          int(cfg.get("opacity", 0.96) * 255))
            mini["last_key"] = key
        except Exception:
            pass

    def mini_update(st):
        b = st.get("block") or {}
        wk = st.get("week") or {}
        mini["pct5"], mini["pct7"] = b.get("pct"), wk.get("pct")
        ml = b.get("mins_left")
        wk_mins = None
        if wk.get("reset_at"):
            wk_mins = max(0, (wk["reset_at"] - datetime.now().astimezone())
                          .total_seconds() / 60)
        fable = wk.get("fable_pct")
        if fable is None and wk.get("fable_local_tok"):
            fable = wk.get("fable_local_share")     # transcript estimate
        def lbl(name, p):
            return (f"{name}  {int(round(p))}%" if p is not None
                    else f"{name}  —", p)
        left5 = ("clock", fmt_time_left(ml) if ml is not None else "—")
        v = cfg.get("gauge_view", "5h")
        if v == "fable":
            # Fable %, the 5-hour clock kept in the middle, "Fable" below
            mini["view_data"] = {"pct": fable, "mid": left5,
                                 "bottom": ("Fable", fable)}
        elif v == "7d":
            mini["view_data"] = {"pct": mini["pct7"],
                                 "mid": ("clock", fmt_time_left(wk_mins)
                                         if wk_mins is not None else "—"),
                                 "bottom": lbl("5H", mini["pct5"])}
        else:
            mini["view_data"] = {"pct": mini["pct5"], "mid": left5,
                                 "bottom": lbl("7D", mini["pct7"])}
        if mini["shown"]:
            mini_render()

    def mini_cycle_view():
        """Right-click on the gauge: cycle what the center shows —
        5-hour -> Fable (weekly bucket) -> 7-day -> back. Persisted."""
        order = ("5h", "fable", "7d")
        cur = cfg.get("gauge_view", "5h")
        cfg["gauge_view"] = order[(order.index(cur) + 1) % 3] \
            if cur in order else "5h"
        save_config(cfg)
        if last_stats["st"]:
            mini_update(last_stats["st"])
        else:
            mini_render()

    def mini_persist_pos():
        """Remember exactly where the widget was dropped (no corner snap)."""
        w = mini["win"]
        cfg["widget_x"], cfg["widget_y"] = w.winfo_x(), w.winfo_y()
        save_config_debounced()

    def mini_on_press(e):
        try:
            mini["win"].focus_force()
        except Exception:
            pass
        mini["drag"] = {"x": e.x_root, "y": e.y_root,
                        "ox": mini["win"].winfo_x(), "oy": mini["win"].winfo_y(),
                        "moved": False}

    def mini_on_motion(e):
        dg = mini["drag"]
        if not dg:
            return
        dx, dy = e.x_root - dg["x"], e.y_root - dg["y"]
        if abs(dx) > 3 or abs(dy) > 3:
            dg["moved"] = True
        mini["win"].geometry(f"+{dg['ox'] + dx}+{dg['oy'] + dy}")

    def mini_hit(e):
        D = mini_diam()
        for name in ("close", "pin"):
            cx, cy, r = mini["regions"].get(name, (0, 0, 0))
            if (e.x - cx) ** 2 + (e.y - cy) ** 2 <= (r * 1.3) ** 2:
                return name
        x0, y0, x1, y1 = mini["regions"].get("chip", (0, 0, 0, 0))
        if x0 <= e.x <= x1 and y0 <= e.y <= y1:
            return "chip"
        return None

    def mini_on_release(e):
        dg = mini["drag"]
        mini["drag"] = None
        if dg and dg["moved"]:
            mini_persist_pos()
            return
        hit = mini_hit(e)
        if hit == "close":
            mini_hide()
        elif hit == "pin":
            cfg["widget_pinned"] = not cfg.get("widget_pinned", True)
            save_config(cfg)
            try:
                mini["win"].attributes("-topmost", cfg["widget_pinned"])
            except Exception:
                pass
            mini_render()
        elif hit == "chip":
            try:
                webbrowser.open(STATUSPAGE_URL)
            except Exception:
                pass

    def mini_on_wheel(e):
        if not (e.state & 0x0004):          # require Ctrl
            return
        step = 0.1 if e.delta > 0 else -0.1
        mini["scale"] = max(0.7, min(1.4, round(mini["scale"] + step, 2)))
        cfg["widget_scale"] = mini["scale"]
        save_config_debounced()
        D = mini_diam()
        mini["win"].geometry(f"{D}x{D}")
        mini_render()

    def mini_show():
        if mini["win"] and mini["win"].winfo_exists():
            mini["win"].deiconify()
        else:
            w = tk.Toplevel(root)
            mini["win"] = w
            w.overrideredirect(True)
            w.attributes("-topmost", cfg.get("widget_pinned", True))
            D = mini_diam()
            sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()
            x = cfg.get("widget_x")
            y = cfg.get("widget_y")
            if x is None or y is None:
                try:
                    import ctypes
                    wa = _work_area_for(
                        ctypes.windll.user32.GetParent(root.winfo_id()))
                except Exception:
                    wa = None
                if wa:
                    x, y = wa[2] - D - 24, wa[3] - D - 24
                else:
                    x, y = sw - D - 24, sh - D - 60
            x, y = _clamp_to_screen(x, y, D, D, margin=D // 2)
            w.geometry(f"{D}x{D}+{int(x)}+{int(y)}")
            w.update_idletasks()
            try:
                _layered_init(w.winfo_id())
            except Exception:
                pass
            w.bind("<Button-1>", mini_on_press)
            w.bind("<B1-Motion>", mini_on_motion)
            w.bind("<ButtonRelease-1>", mini_on_release)
            # double-click (not on pin/close/chip) -> raise the main window;
            # middle-click -> tuck the main window away into the tray
            w.bind("<Double-Button-1>",
                   lambda e: show_window() if mini_hit(e) is None else None)
            w.bind("<Button-2>", lambda e: hide_to_tray())
            # right-click (not on pin/close/chip): cycle 5h -> Fable -> 7d
            w.bind("<Button-3>", lambda e: mini_cycle_view()
                   if mini_hit(e) is None else None)
            w.bind("<MouseWheel>", mini_on_wheel)
            w.bind("<Escape>", lambda e: mini_hide())
        mini["shown"] = True
        cfg["widget_shown"] = True
        save_config(cfg)
        mini["last_key"] = None             # new / re-shown window: must paint
        if last_stats["st"]:
            mini_update(last_stats["st"])   # sets the values, then renders
        else:
            mini_render()

    def mini_hide():
        mini["shown"] = False
        cfg["widget_shown"] = False
        save_config(cfg)
        if mini["win"] and mini["win"].winfo_exists():
            mini["win"].withdraw()

    def mini_toggle():
        mini_hide() if mini["shown"] else mini_show()

    # ---------- settings window (⚙) ----------
    settings_win = {"win": None, "ontop_var": None}

    def open_settings():
        if settings_win["win"] is not None:
            try:
                if settings_win["win"].winfo_exists():
                    settings_win["win"].lift()
                    settings_win["win"].focus_force()
                    return
            except Exception:
                pass
        win = tk.Toplevel(root)
        settings_win["win"] = win
        win.overrideredirect(True)
        win.configure(bg=BG)
        win.attributes("-topmost", True)
        win.geometry(f"+{root.winfo_x() + 36}+{root.winfo_y() + 64}")
        try:
            win.attributes("-alpha", cfg.get("opacity", 0.96))
        except Exception:
            pass

        # focus on any click (for ESC); dragging ONLY from the title bar —
        # a window-wide <B1-Motion> would also fire while dragging the
        # opacity slider and move the whole window along with it
        def settings_click(e):
            # focus the window (for ESC) — but NOT when the click landed in
            # a text input: stealing focus there made the hotkey field (and
            # typed spinbox values) impossible to edit
            if not isinstance(e.widget, (tk.Entry, tk.Spinbox)):
                win.focus_force()
        win.bind("<Button-1>", settings_click)
        win.bind("<Escape>", lambda e: win.destroy())

        hdr_s = tk.Frame(win, bg=BG)
        hdr_s.pack(fill="x", padx=12, pady=(10, 4))
        title_lbl = tk.Label(hdr_s, text=f"⚙ {tr('settings_title')}", bg=BG,
                             fg=ACCENT, font=(FONT, 10, "bold"))
        title_lbl.pack(side="left")

        sdrag = {"x": 0, "y": 0}
        for w_ in (hdr_s, title_lbl):
            w_.bind("<Button-1>", lambda e: sdrag.update(
                x=e.x_root - win.winfo_x(), y=e.y_root - win.winfo_y()))
            w_.bind("<B1-Motion>", lambda e: win.geometry(
                f"+{e.x_root - sdrag['x']}+{e.y_root - sdrag['y']}"))
        x_btn = tk.Label(hdr_s, text="✕", bg=BG, fg=CLOSE_FG,
                         font=(FONT, 11), cursor="hand2")
        x_btn.pack(side="right")
        x_btn.bind("<Button-1>", lambda e: (win.destroy(), "break")[1])

        body_s = tk.Frame(win, bg=BG_CARD)
        body_s.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        def section(txt):
            tk.Label(body_s, text=txt, bg=BG_CARD, fg=FG_DIM,
                     font=(FONT, 8, "bold")).pack(anchor="w",
                                                  padx=10, pady=(8, 0))

        def mkchk(label_txt, var, on_change):
            tk.Checkbutton(body_s, text=label_txt, variable=var,
                           command=on_change, bg=BG_CARD, fg=FG,
                           activebackground=BG_CARD, activeforeground=FG,
                           selectcolor=BG, font=(FONT, 9), anchor="w",
                           cursor="hand2", highlightthickness=0,
                           bd=0).pack(fill="x", padx=10)

        def chk(label_txt, key, command=None):
            var = tk.BooleanVar(value=bool(cfg.get(key, True)))

            def on_change():
                cfg[key] = var.get()
                save_config(cfg)
                if command:
                    command(var.get())
            mkchk(label_txt, var, on_change)
            return var

        def mkspin(parent, lo, hi, var, on_change):
            sb = tk.Spinbox(parent, from_=lo, to=hi, width=4, textvariable=var,
                            command=on_change, bg=BG, fg=FG,
                            buttonbackground=BG_CARD, insertbackground=FG,
                            selectbackground=ACCENT, selectforeground=BG,
                            highlightthickness=0, bd=0, font=(FONT, 9))
            sb.bind("<Return>", lambda e: on_change())     # typed values too
            sb.bind("<FocusOut>", lambda e: on_change())
            return sb

        # opacity (live)
        section(tr("set_opacity"))
        op_var = tk.IntVar(value=int(cfg.get("opacity", 0.96) * 100))

        def on_opacity(v):
            cfg["opacity"] = int(v) / 100
            for w_ in (root, win):
                try:
                    w_.attributes("-alpha", cfg["opacity"])
                except Exception:
                    pass
            if mini["shown"]:           # layered widget: re-blit with new alpha
                mini_render()
            save_config_debounced()
        tk.Scale(body_s, from_=50, to=100, orient="horizontal",
                 variable=op_var, command=on_opacity, bg=BG_CARD, fg=FG,
                 troughcolor=BAR, activebackground=ACCENT,
                 highlightthickness=0, bd=0, font=(FONT, 8)
                 ).pack(fill="x", padx=10)

        # window behavior (live)
        def on_ontop(val):
            root.attributes("-topmost", val)
            pin_btn.config(fg=ACCENT if val else FG_DIM)
        settings_win["ontop_var"] = chk(tr("set_ontop"), "always_on_top",
                                        on_ontop)
        chk(tr("set_taskbar"), "show_in_taskbar", apply_taskbar)

        # start with Windows: HKCU Run entry; the registry is the truth, so
        # a refused write snaps the checkbox back to the real state
        auto_var = tk.BooleanVar(value=autostart_enabled())

        def on_autostart():
            if not set_autostart(auto_var.get()):
                auto_var.set(autostart_enabled())
        mkchk(tr("set_autostart"), auto_var, on_autostart)

        # notifications (live)
        section(tr("sect_notif"))
        chk(tr("set_notif"), "notifications")
        chk(tr("set_sound"), "notify_sound")
        chk(tr("set_usage"), "notify_usage")
        chk(tr("set_endwarn"), "notify_window_end")

        def on_status_toggle(val):
            if val:
                _status_cache["ts"] = 0     # force a fresh fetch on re-enable
                fetch_status_async()        # immediate; the loop keeps ticking
            else:
                apply_status(None, "")      # hides the dot
        chk(tr("set_status"), "status_indicator", on_status_toggle)

        # refresh interval (live, applies from the next cycle)
        section(tr("set_refresh"))
        ref_fr = tk.Frame(body_s, bg=BG_CARD)
        ref_fr.pack(fill="x", padx=10)
        ref_var = tk.IntVar(value=int(cfg.get("refresh_seconds", 30)))

        def on_refresh_sel():
            cfg["refresh_seconds"] = ref_var.get()
            save_config(cfg)
        for sec in (30, 60, 120, 180, 300):
            tk.Radiobutton(ref_fr, text=f"{sec}s", value=sec, variable=ref_var,
                           command=on_refresh_sel, bg=BG_CARD, fg=FG,
                           activebackground=BG_CARD, activeforeground=FG,
                           selectcolor=BG, font=(FONT, 9), cursor="hand2",
                           highlightthickness=0, bd=0).pack(side="left",
                                                            padx=(0, 5))

        # language (needs restart)
        section(tr("set_lang"))
        lang_fr = tk.Frame(body_s, bg=BG_CARD)
        lang_fr.pack(fill="x", padx=10)
        lang_var = tk.StringVar(value=cfg.get("language", "en"))
        lang_note = tk.Label(body_s, text="", bg=BG_CARD, fg=WARN,
                             font=(FONT, 8))

        def on_lang_sel():
            cfg["language"] = lang_var.get()
            save_config(cfg)
            lang_note.config(text=tr("restart_note"))
            lang_note.pack(anchor="w", padx=10)
        langs = (("en", "English"), ("fr", "Français"), ("de", "Deutsch"),
                 ("it", "Italiano"), ("es", "Español"), ("ro", "Română"))
        for i, (code, label_txt) in enumerate(langs):
            tk.Radiobutton(lang_fr, text=label_txt, value=code,
                           variable=lang_var, command=on_lang_sel,
                           bg=BG_CARD, fg=FG, activebackground=BG_CARD,
                           activeforeground=FG, selectcolor=BG, font=(FONT, 9),
                           cursor="hand2", highlightthickness=0, bd=0,
                           anchor="w").grid(row=i // 3, column=i % 3,
                                            sticky="w", padx=(0, 8))

        # desktop mini-widget
        section(tr("set_widget"))
        show_var = tk.BooleanVar(value=mini["shown"])

        def on_show():
            mini_show() if show_var.get() else mini_hide()
        tk.Checkbutton(body_s, text=tr("set_widget_show"), variable=show_var,
                       command=on_show, bg=BG_CARD, fg=FG,
                       activebackground=BG_CARD, activeforeground=FG,
                       selectcolor=BG, font=(FONT, 9), anchor="w",
                       cursor="hand2", highlightthickness=0, bd=0
                       ).pack(fill="x", padx=10)
        thr_fr = tk.Frame(body_s, bg=BG_CARD)
        thr_fr.pack(fill="x", padx=10, pady=(2, 0))
        lo_var = tk.IntVar(value=int(cfg.get("widget_lo", 60)))
        hi_var = tk.IntVar(value=int(cfg.get("widget_hi", 85)))

        def on_thr():
            lo, hi = lo_var.get(), hi_var.get()
            cfg["widget_lo"], cfg["widget_hi"] = lo, min(max(hi, lo + 1), 100)
            hi_var.set(cfg["widget_hi"])
            save_config(cfg)
            mini_render()
        tk.Label(thr_fr, text=tr("set_widget_lo"), bg=BG_CARD, fg=FG,
                 font=(FONT, 9)).pack(side="left")
        tk.Spinbox(thr_fr, from_=0, to=99, width=4, textvariable=lo_var,
                   command=on_thr, bg=BG, fg=FG, buttonbackground=BG_CARD,
                   insertbackground=FG, selectbackground=ACCENT,
                   selectforeground=BG,
                   highlightthickness=0, bd=0, font=(FONT, 9)).pack(side="left",
                                                                    padx=(4, 12))
        tk.Label(thr_fr, text=tr("set_widget_hi"), bg=BG_CARD, fg=FG,
                 font=(FONT, 9)).pack(side="left")
        tk.Spinbox(thr_fr, from_=1, to=100, width=4, textvariable=hi_var,
                   command=on_thr, bg=BG, fg=FG, buttonbackground=BG_CARD,
                   insertbackground=FG, selectbackground=ACCENT,
                   selectforeground=BG,
                   highlightthickness=0, bd=0, font=(FONT, 9)).pack(side="left",
                                                                    padx=(4, 0))
        tk.Label(body_s, text=tr("set_widget_hint"), bg=BG_CARD, fg=FG_DIM,
                 font=(FONT, 8), wraplength=int(260 * UI), justify="left").pack(
            anchor="w", padx=10, pady=(3, 0))

        # terminal grid (▦ / F7 / tray): target monitor, columns, gap
        section(tr("set_grid"))
        gm_fr = tk.Frame(body_s, bg=BG_CARD)
        gm_fr.pack(fill="x", padx=10)
        tk.Label(gm_fr, text=tr("set_grid_monitor") + ":", bg=BG_CARD, fg=FG,
                 font=(FONT, 9)).grid(row=0, column=0, sticky="w",
                                      padx=(0, 6))
        gmon_var = tk.IntVar(value=int(cfg.get("grid_monitor", 0) or 0))

        def on_gmon():
            cfg["grid_monitor"] = gmon_var.get()
            save_config(cfg)
        mon_choices = [(0, tr("grid_mon_same"))]
        try:
            mon_choices += [(i, f"{i}  ({m['w']}×{m['h']})")
                            for i, m in enumerate(list_monitors(), 1)]
        except Exception:
            pass
        for i, (val, txt) in enumerate(mon_choices):
            # first row: label + "widget's monitor"; then 2 monitors per row
            r_, c_ = (0, 1) if i == 0 else (1 + (i - 1) // 2, 1 + (i - 1) % 2)
            tk.Radiobutton(gm_fr, text=txt, value=val, variable=gmon_var,
                           command=on_gmon, bg=BG_CARD, fg=FG,
                           activebackground=BG_CARD, activeforeground=FG,
                           selectcolor=BG, font=(FONT, 9), cursor="hand2",
                           highlightthickness=0, bd=0, anchor="w").grid(
                row=r_, column=c_, sticky="w", padx=(0, 8))
        go_fr = tk.Frame(body_s, bg=BG_CARD)
        go_fr.pack(fill="x", padx=10, pady=(2, 0))
        gcols_var = tk.IntVar(value=int(cfg.get("grid_cols", 0) or 0))
        ggap_var = tk.IntVar(value=int(cfg.get("grid_gap", 8)))

        def on_grid_opts():
            try:            # a half-typed spinbox is not an int yet: ignore
                cols_, gap_ = int(gcols_var.get()), int(ggap_var.get())
            except Exception:
                return
            cfg["grid_cols"] = max(0, min(8, cols_))
            cfg["grid_gap"] = max(0, min(64, gap_))
            save_config(cfg)
        tk.Label(go_fr, text=tr("set_grid_cols"), bg=BG_CARD, fg=FG,
                 font=(FONT, 9)).pack(side="left")
        mkspin(go_fr, 0, 8, gcols_var, on_grid_opts).pack(side="left",
                                                          padx=(4, 4))
        tk.Label(go_fr, text=tr("grid_auto"), bg=BG_CARD, fg=FG_DIM,
                 font=(FONT, 8)).pack(side="left", padx=(0, 12))
        tk.Label(go_fr, text=tr("set_grid_gap"), bg=BG_CARD, fg=FG,
                 font=(FONT, 9)).pack(side="left")
        mkspin(go_fr, 0, 64, ggap_var, on_grid_opts).pack(side="left",
                                                          padx=(4, 0))
        # how windows travel to their cells (default: instant, as before)
        gl_fr = tk.Frame(body_s, bg=BG_CARD)
        gl_fr.pack(fill="x", padx=10, pady=(2, 0))
        tk.Label(gl_fr, text=tr("set_glide") + ":", bg=BG_CARD, fg=FG,
                 font=(FONT, 9)).pack(side="left", padx=(0, 6))
        glide_var = tk.StringVar(value=str(cfg.get("grid_glide", "off")))

        def on_glide():
            cfg["grid_glide"] = glide_var.get()
            save_config(cfg)
        for val, key in (("off", "glide_off"), ("line", "glide_line"),
                         ("arc", "glide_arc")):
            tk.Radiobutton(gl_fr, text=tr(key), value=val, variable=glide_var,
                           command=on_glide, bg=BG_CARD, fg=FG,
                           activebackground=BG_CARD, activeforeground=FG,
                           selectcolor=BG, font=(FONT, 9), cursor="hand2",
                           highlightthickness=0, bd=0).pack(side="left",
                                                            padx=(0, 6))
        fx_var = tk.BooleanVar(value=bool(cfg.get("grid_fx")))

        def on_fx():
            cfg["grid_fx"] = fx_var.get()
            save_config(cfg)
        mkchk(tr("set_fx"), fx_var, on_fx)
        # global shortcut: type a combo, applied on Enter / focus-out
        hk_fr = tk.Frame(body_s, bg=BG_CARD)
        hk_fr.pack(fill="x", padx=10, pady=(2, 0))
        tk.Label(hk_fr, text=tr("set_hotkey") + ":", bg=BG_CARD, fg=FG,
                 font=(FONT, 9)).pack(side="left", padx=(0, 6))
        hk_var = tk.StringVar(value=cfg.get("grid_hotkey", ""))
        hk_entry = tk.Entry(hk_fr, textvariable=hk_var, width=14, bg=BG,
                            fg=FG, insertbackground=FG,
                            selectbackground=ACCENT, selectforeground=BG,
                            highlightthickness=0, bd=0, font=(FONT, 9))
        hk_entry.pack(side="left", padx=(0, 8))
        hk_state = tk.Label(hk_fr, text="", bg=BG_CARD, fg=FG_DIM,
                            font=(FONT, 8))
        hk_state.pack(side="left")

        def hk_show_status():
            st_ = grid_hotkey.status
            hk_state.config(
                text=(tr("hotkey_ok") if st_ == "ok" else
                      tr("hotkey_bad") if st_ == "error" else
                      tr("hotkey_off")),
                fg=(GOOD if st_ == "ok" else
                    BAD if st_ == "error" else FG_DIM))

        def on_hotkey(_=None):
            combo = hk_var.get().strip()[:40]
            if combo == cfg.get("grid_hotkey", "") and hk_state.cget("text"):
                return
            cfg["grid_hotkey"] = combo
            save_config(cfg)
            grid_hotkey.set(combo)
            root.after(250, hk_show_status)   # registration is async
        hk_entry.bind("<Return>", on_hotkey)
        hk_entry.bind("<FocusOut>", on_hotkey)
        tk.Label(hk_fr, text=tr("hotkey_hint"), bg=BG_CARD, fg=FG_DIM,
                 font=(FONT, 8)).pack(side="right")
        hk_show_status()
        tk.Label(body_s, text=tr("set_grid_hint"), bg=BG_CARD, fg=FG_DIM,
                 font=(FONT, 8), wraplength=int(260 * UI), justify="left").pack(
            anchor="w", padx=10, pady=(3, 0))

        # donate
        tk.Frame(body_s, bg=BAR, height=1).pack(fill="x", padx=10, pady=(9, 0))
        donate = tk.Label(body_s, text=tr("donate"), bg=BG_CARD, fg=ACCENT,
                          font=(FONT, 10, "bold"), cursor="hand2")
        donate.pack(anchor="w", padx=10, pady=(7, 0))
        donate.bind("<Button-1>", lambda e: webbrowser.open(KOFI_URL))
        tk.Label(body_s,
                 text=f"Claude Usage Widget v{APP_VERSION}"
                      " · Designed by Alexandru Draghici",
                 bg=BG_CARD, fg=FG_DIM, font=(FONT, 8)).pack(anchor="w",
                                                             padx=10)

        tk.Frame(body_s, bg=BG_CARD, height=8).pack()

    mkbtn("✕", quit_app, fg=CLOSE_FG)
    mkbtn("—", minimize_window)
    pin_btn = None
    def toggle_pin():
        cfg["always_on_top"] = not cfg["always_on_top"]
        root.attributes("-topmost", cfg["always_on_top"])
        pin_btn.config(fg=ACCENT if cfg["always_on_top"] else FG_DIM)
        save_config(cfg)
        try:
            if settings_win["ontop_var"]:
                settings_win["ontop_var"].set(cfg["always_on_top"])
        except Exception:
            pass
    pin_btn = mkbtn("📌", toggle_pin, fg=ACCENT if cfg["always_on_top"] else FG_DIM)
    mkbtn("⟳", lambda: refresh(manual=True))
    mkbtn("⚙", lambda: open_settings())
    mkbtn("◔", lambda: mini_toggle(), size=13)   # +2 to optically match ⚙
    mkbtn("▦", lambda: grid_now())                # snap terminals into a grid
    mkbtn("☕", lambda: webbrowser.open(KOFI_URL))   # donate / ko-fi

    body = tk.Frame(root, bg=BG)
    body.pack(fill="both", expand=True, padx=pad, pady=(0, 10))

    def card(title_txt):
        c = tk.Frame(body, bg=BG_CARD)
        c.pack(fill="x", pady=4)
        hdr = tk.Label(c, text=title_txt, bg=BG_CARD, fg=FG_DIM,
                       font=(FONT, 8, "bold"))
        hdr.pack(anchor="w", padx=10, pady=(7, 0))
        return c, hdr

    def row(parent, left="", right="", big=False, color=FG):
        r = tk.Frame(parent, bg=BG_CARD)
        r.pack(fill="x", padx=10, pady=(1, 0))
        l = tk.Label(r, text=left, bg=BG_CARD, fg=color,
                     font=(FONT, 13 if big else 9, "bold" if big else "normal"))
        l.pack(side="left")
        rl = tk.Label(r, text=right, bg=BG_CARD, fg=FG_DIM, font=(FONT, 9))
        rl.pack(side="right")
        return l, rl

    def spacer(parent, h=7):
        tk.Frame(parent, bg=BG_CARD, height=h).pack()

    # ---------- account ----------
    c_acc, _ = card(tr("acct_card"))
    acc_email, acc_plan = row(c_acc, "—", "")
    acc_org, acc_uuid = row(c_acc, "", "")
    spacer(c_acc)

    # ---------- 5h window ----------
    c_block, blk_hdr = card(tr("block_card"))
    blk_main, blk_reset = row(c_block, "—", "", big=True)
    bar_bg = tk.Frame(c_block, bg=BAR, height=BARH)
    bar_bg.pack(fill="x", padx=10, pady=(5, 2))
    bar_fg = tk.Frame(bar_bg, bg=GOOD, height=BARH, width=0)
    bar_fg.place(x=0, y=0, relheight=1)
    blk_sub, blk_burn = row(c_block)
    spacer(c_block)

    # ---------- 7-day window ----------
    c_week, _ = card(tr("week_card"))
    wk_main, wk_reset = row(c_week, "—", "", big=True)
    wbar_bg = tk.Frame(c_week, bg=BAR, height=BARH)
    wbar_bg.pack(fill="x", padx=10, pady=(5, 2))
    wbar_fg = tk.Frame(wbar_bg, bg=GOOD, height=BARH, width=0)
    wbar_fg.place(x=0, y=0, relheight=1)
    wk_sub, wk_right = row(c_week)
    # per-model weekly split: Fable always shown; Opus/Sonnet when reported.
    # Font 8 + trimming keeps the row inside the card width (a wider row
    # would grow the whole pack-propagated window)
    wk_split_row = tk.Frame(c_week, bg=BG_CARD)
    wk_split_row.pack(fill="x", padx=10, pady=(1, 0))
    wk_fable = tk.Label(wk_split_row, text="", bg=BG_CARD, fg=FG_DIM,
                        font=(FONT, 8))
    wk_fable.pack(side="left")
    wk_models = tk.Label(wk_split_row, text="", bg=BG_CARD, fg=FG_DIM,
                         font=(FONT, 8))
    wk_models.pack(side="right")
    spacer(c_week)

    # ---------- sessions (active ⇄ idle) ----------
    c_sess = tk.Frame(body, bg=BG_CARD)
    c_sess.pack(fill="x", pady=4)
    sess_hdr_row = tk.Frame(c_sess, bg=BG_CARD)
    sess_hdr_row.pack(fill="x", padx=10, pady=(7, 0))
    sess_hdr = tk.Label(sess_hdr_row, text=tr("sess_card", n=0), bg=BG_CARD,
                        fg=FG_DIM, font=(FONT, 8, "bold"))
    sess_hdr.pack(side="left")
    sess_toggle = tk.Label(sess_hdr_row, text="", bg=BG_CARD, fg=ACCENT,
                           font=(FONT, 8, "bold"), cursor="hand2")
    sess_toggle.pack(side="right")
    sess_container = tk.Frame(c_sess, bg=BG_CARD)
    sess_container.pack(fill="x")
    spacer(c_sess)

    # ---------- statistics ----------
    c_tot, _ = card(tr("stats_card"))
    today_l, today_r = row(c_tot, f"{tr('today')}: —")
    total_l, total_r = row(c_tot, f"{tr('total')}: —")
    spacer(c_tot)

    # ---------- tools ----------
    def flash_label(label, text, color, ms=1800):
        """Temporarily replace a label's text/color, then restore. Rapid
        re-flashes cancel the pending restore and keep the ORIGINAL text,
        so a second click can never 'restore' the feedback message itself."""
        pending = getattr(label, "_flash_id", None)
        if pending is not None:
            try:
                label.after_cancel(pending)
            except Exception:
                pass
        else:
            label._flash_orig = (label.cget("text"), label.cget("fg"))

        def back():
            label._flash_id = None
            try:
                label.config(text=label._flash_orig[0],
                             fg=label._flash_orig[1])
            except Exception:
                pass
        label.config(text=text, fg=color)
        label._flash_id = label.after(ms, back)

    def copy_text(text, label, ok_msg=None):
        root.clipboard_clear()
        root.clipboard_append(text)
        flash_label(label, ok_msg or tr("copied_term"), GOOD)

    c_tools, _ = card(tr("tools_card"))

    def tool_row(icon, name):
        r = tk.Frame(c_tools, bg=BG_CARD, cursor="hand2")
        r.pack(fill="x", padx=10, pady=(2, 0))
        l = tk.Label(r, text=f"{icon} {name}", bg=BG_CARD, fg=FG,
                     font=(FONT, 9), cursor="hand2")
        l.pack(side="left")
        h = tk.Label(r, text="…", bg=BG_CARD, fg=FG_DIM,
                     font=(FONT, 8), cursor="hand2")
        h.pack(side="right")
        return r, l, h

    r1, l1, h1 = tool_row("📋", tr("tool_monitor"))
    for w_ in (r1, l1, h1):
        w_.bind("<Button-1>", lambda e: (copy_text(CMD_MONITOR, h1), "break")[1])

    r2, l2, h2 = tool_row("📋", tr("tool_statusline"))
    for w_ in (r2, l2, h2):
        w_.bind("<Button-1>", lambda e: (copy_text(CMD_STATUSLINE, h2), "break")[1])

    r3, l3, h3 = tool_row("▸", tr("tool_ext"))
    ext_panel = tk.Frame(c_tools, bg=BG_CARD)
    tools_spacer = tk.Frame(c_tools, bg=BG_CARD, height=7)
    tools_spacer.pack()

    ext_state = {"open": False, "loading": False}

    def render_ext(rows, err):
        ext_state["loading"] = False
        for w_ in ext_panel.winfo_children():
            w_.destroy()
        if not rows:
            tk.Label(ext_panel, text=err or tr("ccusage_nodata"), bg=BG_CARD,
                     fg=WARN, font=(FONT, 8), wraplength=W - 50,
                     justify="left").pack(anchor="w")
            return
        mx = max((r["tokens"] for r in rows), default=1) or 1
        for r in rows:
            bar = "▮" * max(1, round(10 * r["tokens"] / mx))
            line = (f"{r['date'][5:]:>5}  {bar:<10}"
                    f"{fmt_tok(r['tokens']):>7}  ${r['cost']:.2f}")
            tk.Label(ext_panel, text=line, bg=BG_CARD, fg=FG,
                     font=(MONO, 8)).pack(anchor="w")
        tot_t = sum(r["tokens"] for r in rows)
        tot_c = sum(r["cost"] for r in rows)
        tk.Label(ext_panel, text=f"{'Σ':>5}  {'':<10}{fmt_tok(tot_t):>7}  "
                                 f"${tot_c:.2f}",
                 bg=BG_CARD, fg=ACCENT, font=(MONO, 8, "bold")).pack(anchor="w")

    def load_ext(force=False):
        if ext_state["loading"]:
            return
        ext_state["loading"] = True
        for w_ in ext_panel.winfo_children():
            w_.destroy()
        tk.Label(ext_panel, text=tr("ccusage_loading"), bg=BG_CARD,
                 fg=FG_DIM, font=(FONT, 8)).pack(anchor="w")

        def work():
            rows, err = fetch_ccusage_daily(force)
            try:
                root.after(0, lambda: render_ext(rows, err))
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def toggle_ext():
        ext_state["open"] = not ext_state["open"]
        if ext_state["open"]:
            l3.config(text=f"▾ {tr('tool_ext')}")
            ext_panel.pack(fill="x", padx=14, pady=(3, 0), before=tools_spacer)
            load_ext()
        else:
            l3.config(text=f"▸ {tr('tool_ext')}")
            ext_panel.pack_forget()

    for w_ in (r3, l3, h3):
        w_.bind("<Button-1>", lambda e: (toggle_ext(), "break")[1])

    footer = tk.Label(root, text="", bg=BG, fg=FOOTER_FG, font=(FONT, 7))
    footer.pack(pady=(0, 6))

    # debounced config writes: sliders / wheel-resize / drags fire dozens of
    # times per second — coalesce them into one atomic save
    save_timer = {"id": None}

    def save_config_debounced(delay=600):
        if save_timer["id"] is not None:
            try:
                root.after_cancel(save_timer["id"])
            except Exception:
                pass

        def _flush():
            save_timer["id"] = None
            save_config(cfg)
        save_timer["id"] = root.after(delay, _flush)

    # footer countdown: seconds until the next AUTO refresh (a manual ⟳/F5
    # restarts the interval, so the counter resets with it)
    next_at = {"t": None, "id": None}
    footer_base = {"text": ""}

    def render_footer():
        if next_at["t"] is not None and footer_base["text"]:
            rem = max(0, int(round(next_at["t"] - time.time())))
            footer.config(text=f"{footer_base['text']}  ·  {tr('next_in', s=rem)}")
        else:
            footer.config(text=footer_base["text"])

    def set_footer(text):
        footer_base["text"] = text
        render_footer()

    def arm_next_refresh():
        # cancel any pending tick first, so a manual ⟳ / F5 resets the counter
        # instead of stacking a second timer chain
        if next_at["id"] is not None:
            try:
                root.after_cancel(next_at["id"])
            except Exception:
                pass
        sec = int(cfg.get("refresh_seconds", REFRESH_SECONDS))
        next_at["t"] = time.time() + sec
        next_at["id"] = root.after(sec * 1000, refresh)

    def tick_footer():
        render_footer()
        root.after(1000, tick_footer)

    def copy_session_id(sid, label):
        copy_text(sid, label, ok_msg=tr("copied"))

    def focus_terminal(s, lbl=None, maximize=False):
        """Click on a session row -> bring its terminal to the front (and,
        for the row click, maximize it). The window/process sweep runs on a
        worker thread so the click never stalls the UI; SetForegroundWindow
        still succeeds because our process is the foreground one at click
        time."""
        def work():
            hwnd = None
            try:
                hwnd = find_terminal_hwnd(s["file"])
            except Exception:
                hwnd = None
            if hwnd:
                try:
                    _bring_to_front(hwnd, maximize)
                    return
                except Exception:
                    pass
            if lbl is None:
                return

            def notfound():
                flash_label(lbl, tr("term_notfound"), WARN)
            try:
                root.after(0, notfound)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    # ---------- session info popup (right-click on a session row) ----------
    info_pop = {"win": None, "timer": None}

    def close_session_info(_=None):
        w, t = info_pop["win"], info_pop["timer"]
        info_pop["win"] = info_pop["timer"] = None
        if t is not None:
            try:
                root.after_cancel(t)
            except Exception:
                pass
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass

    def show_session_info(s):
        """What /status would show inside that terminal, read from the
        session's transcript + local config. Opened by hovering a row for
        2 s; stays while the pointer is on the row or on the panel, and
        closes on leave (300 ms grace), click, Esc or after 25 s."""
        close_session_info()
        info_pop["sess_id"] = s["id"]
        info = session_info(s["file"])
        acc = (last_stats["st"] or {}).get("account")

        def tail(v, n):                  # paths: keep the end
            v = str(v)
            return v if len(v) <= n else "…" + v[-(n - 1):]

        def head(v, n):                  # prose: keep the start
            v = " ".join(str(v).split())
            return v if len(v) <= n else v[:n - 1] + "…"

        env = session_env(info["cwd"], s["id"])
        login = login_info()
        try:                                  # the session's terminal window
            hwnd = find_terminal_hwnd(s["file"])
            term = _window_title(hwnd) if hwnd else ""
        except Exception:
            term = ""
        rows = []
        if info["version"]:
            rows.append((tr("si_version"), f"v{info['version']}"
                         + (f" · {info['entry']}" if info["entry"] else "")
                         + (f" · {env['install']}" if env.get("install") else "")))
        rows.append((tr("si_id"), s["id"]))
        if s.get("name"):
            rows.append((tr("si_name"), s["name"]
                         + (f" · pid {s['pid']}" if s.get("pid") else "")))
        if info.get("color"):
            rows.append((tr("si_color"), info["color"]))
        if info["bridge"]:
            rows.append((tr("si_bridge"), info["bridge"]))
        if info["cwd"]:
            rows.append((tr("si_cwd"), info["cwd"]))      # full path, wraps
        if info["branch"]:
            rows.append((tr("si_branch"), info["branch"]))
        if info["model"]:
            v = info["model"]
            if info["effort"]:
                v += f" · {info['effort']}"
            if info["speed"] == "fast":
                v += " · fast"
            rows.append((tr("si_model"), v))
        if info["perm"]:
            v = info["perm"]
            if info["mode"] and info["mode"] != "normal":
                v += f" · {info['mode']}"
            rows.append((tr("si_perm"), v))
        parts = [login] if login else []
        if acc:
            parts.append(acc["email"])
            if acc["org"] and acc["org"] != acc["email"]:   # personal accounts
                parts.append(acc["org"] + (f" ({acc['role']})"    # repeat the email
                                           if acc["role"] else ""))
        if parts:
            rows.append((tr("si_login"), " · ".join(parts)))
        rows.append((tr("si_memory"), ", ".join(env["memory"]) or tr("si_none")))
        rows.append((tr("si_mcp"), ", ".join(env["mcp"]) or tr("si_none")))
        sett = list(env["settings"])
        if env.get("managed"):
            sett.insert(0, f"{tr('si_managed')}: {env['managed']}")
        rows.append((tr("si_settings"), ", ".join(sett) or tr("si_none")))
        # rate limits: the official 5h / 7d windows the main cards show
        st_all = last_stats["st"] or {}
        b_, w_ = st_all.get("block") or {}, st_all.get("week") or {}
        lim = []
        if b_.get("pct") is not None:
            lim.append(f"5h {b_['pct']:.0f}%"
                       + (f" ({tr('reset', t=f'{b_['reset_at']:%H:%M}')})"
                          if b_.get("reset_at") else ""))
        if w_.get("pct") is not None:
            lim.append(f"7d {w_['pct']:.0f}%")
        if lim:
            rows.append((tr("si_limits"), " · ".join(lim)))
        # prompt cache, per session: hit ratio = cache reads / all input
        sp = s.get("split") or {}
        tot_in = sp.get("in", 0) + sp.get("cache_r", 0) + sp.get("cache_w", 0)
        if tot_in:
            rows.append((tr("si_cache"),
                         f"{100 * sp.get('cache_r', 0) / tot_in:.0f}% {tr('si_hit')}"
                         f" · {fmt_tok(sp.get('cache_w', 0))} {tr('si_recached')}"
                         f" · {fmt_tok(sp.get('in', 0))} uncached"))
        rows.append((tr("si_terminal"), term or tr("term_notfound")))
        if s.get("ctx_left") is not None:
            rows.append((tr("si_context"),
                         tr("ctx_left", p=f"{s['ctx_left']:.0f}")))
        if info["started"] or info["last"]:
            st_ = info["started"].astimezone() if info["started"] else None
            la_ = info["last"].astimezone() if info["last"] else None
            v = ((f"{st_:%d.%m %H:%M}" if st_ else "—") + "  →  "
                 + (f"{la_:%H:%M}" if la_ else "—"))
            m = int(s.get("idle_min") or 0)
            if m >= 1:
                v += "  (" + (tr("idle_m", m=m) if m < 60
                              else tr("idle_h", h=m // 60)) + ")"
            rows.append((tr("si_time"), v))
        act = f"{s['msgs']} {tr('replies')} · {fmt_tok(s['tokens'])} tok"
        if s.get("cost") is not None:
            act += f" · ~${s['cost']:.2f}"
        if s.get("models") and s["models"] != "-":
            act += f" · {s['models']}"
        ln = env.get("lines")
        if ln and ln[0] is not None:
            act += f" · +{ln[0]}/−{ln[1] or 0} {tr('si_lines')}"
        rows.append((tr("si_activity"), act))
        if s.get("status") in ST_LABEL:
            rows.append((tr("si_status"), tr(ST_LABEL[s["status"]])))
        if info["prompt"]:
            rows.append((tr("si_prompt"), head(info["prompt"], 120)))

        w = tk.Toplevel(root)
        info_pop["win"] = w
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=ACCENT)                        # 1 px accent border
        inner = tk.Frame(w, bg=TIP_BG)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        title = session_label(s)
        tk.Label(inner, text=f"✳ {head(title, 34)}  ·  {tr('si_title')}",
                 bg=TIP_BG, fg=ACCENT, font=(FONT, 9, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=10, pady=(6, 3))
        for i, (k, v) in enumerate(rows, 1):
            tk.Label(inner, text=k, bg=TIP_BG, fg=FG_DIM, font=(FONT, 8)).grid(
                row=i, column=0, sticky="ne", padx=(10, 8), pady=1)
            tk.Label(inner, text=v, bg=TIP_BG, fg=FG,
                     font=(MONO, 8) if k == tr("si_id") else (FONT, 8),
                     justify="left", wraplength=int(300 * UI)).grid(
                row=i, column=1, sticky="w", padx=(0, 10), pady=1)
        tk.Label(inner, text=tr("si_hint"), bg=TIP_BG, fg=FOOTER_FG,
                 font=(FONT, 7), wraplength=int(300 * UI),
                 justify="left").grid(row=len(rows) + 1, column=0,
                                      columnspan=2, sticky="w", padx=10,
                                      pady=(4, 6))
        w.update_idletasks()
        pw, ph = w.winfo_reqwidth(), w.winfo_reqheight()
        px, py = root.winfo_pointerxy()
        x, y = px + 14, py + 14                # never under the pointer
        try:
            import ctypes
            wa = _work_area_for(ctypes.windll.user32.GetParent(root.winfo_id()))
        except Exception:
            wa = None
        if wa:
            x = max(wa[0], min(x, wa[2] - pw))
            y = max(wa[1], min(y, wa[3] - ph))
        w.geometry(f"+{x}+{y}")
        w.bind("<Button-1>", close_session_info)      # labels inherit via
        w.bind("<Enter>", lambda e: hover_cancel_hide())   # the toplevel
        w.bind("<Leave>", lambda e: hover_schedule_hide())  # bindtag
        info_pop["timer"] = root.after(25000, close_session_info)

    # hover plumbing: 2 s dwell on a row opens the panel for that session;
    # leaving the row OR the panel closes it after a short grace period so
    # the pointer can travel from the row onto the panel to read it
    hover = {"show": None, "hide": None}

    def hover_cancel_hide():
        if hover["hide"] is not None:
            try:
                root.after_cancel(hover["hide"])
            except Exception:
                pass
            hover["hide"] = None

    def hover_schedule_hide(delay=300):
        hover_cancel_hide()
        hover["hide"] = root.after(delay, close_session_info)

    def hover_enter(row):
        hover_cancel_hide()
        s_ = row["sess"]
        if not s_:
            return
        if info_pop["win"] is not None and info_pop.get("sess_id") == s_["id"]:
            return                              # already showing this one
        hover_leave_timer()
        hover["show"] = root.after(2000, lambda: row["sess"] is s_
                                   and show_session_info(s_))

    def hover_leave_timer():
        if hover["show"] is not None:
            try:
                root.after_cancel(hover["show"])
            except Exception:
                pass
            hover["show"] = None

    def hover_leave(row):
        hover_leave_timer()
        if info_pop["win"] is not None:
            hover_schedule_hide()

    def open_session_folder(s_, lbl):
        cwd = s_.get("cwd")
        if cwd and os.path.isdir(cwd):
            try:
                os.startfile(cwd)               # Explorer
                return
            except Exception:
                pass
        flash_label(lbl, tr("folder_missing"), WARN)

    # Anti-flicker: rows are created once and recycled. A refresh only calls
    # .config() on existing labels (no repaint storm); rows are packed /
    # unpacked ONLY when the session count actually changes, which is the
    # only time the window may legitimately change height.
    sess_rows = []
    sess_empty = {"lbl": None}

    def _make_sess_row():
        r_1 = tk.Frame(sess_container, bg=BG_CARD)
        dot_lbl = tk.Label(r_1, bg=BG_CARD, font=(FONT, 9, "bold"),
                           cursor="hand2")                # status / identity
        dot_lbl.pack(side="left", padx=(0, 3))
        name_lbl = tk.Label(r_1, bg=BG_CARD, font=(FONT, 9, "bold"),
                            cursor="hand2")
        name_lbl.pack(side="left")
        state_lbl = tk.Label(r_1, bg=BG_CARD, font=(FONT, 8, "bold"))
        state_lbl.pack(side="right")
        tok_lbl = tk.Label(r_1, bg=BG_CARD, fg=FG_DIM, font=(FONT, 8))
        tok_lbl.pack(side="right")
        r_2 = tk.Frame(sess_container, bg=BG_CARD)
        id_lbl = tk.Label(r_2, bg=BG_CARD, fg=FG_DIM, font=(MONO, 8),
                          cursor="hand2")
        id_lbl.pack(side="left")
        model_lbl = tk.Label(r_2, bg=BG_CARD, fg=FG_DIM, font=(FONT, 8))
        model_lbl.pack(side="right")
        row = {"r1": r_1, "r2": r_2, "dot": dot_lbl, "name": name_lbl,
               "state": state_lbl, "tok": tok_lbl, "id": id_lbl,
               "model": model_lbl, "sess": None, "visible": False}
        # mouse model for BOTH lines of a row (active and idle alike):
        #   click (press + release, no drag)  -> copy the session id
        #   right-click                       -> open the project folder
        #   middle-click                      -> terminal to front, maximized
        #   hover 2 s                         -> the /status info panel
        press = {"x": 0, "y": 0}

        def on_press(e):
            press.update(x=e.x_root, y=e.y_root)

        def on_click(e):
            if (row["sess"] and abs(e.x_root - press["x"]) <= 3
                    and abs(e.y_root - press["y"]) <= 3):
                copy_session_id(row["sess"]["id"], id_lbl)
        for w_ in (r_1, r_2, dot_lbl, name_lbl, state_lbl, tok_lbl, id_lbl,
                   model_lbl):
            w_.bind("<Button-1>", on_press)
            w_.bind("<ButtonRelease-1>", on_click)
            w_.bind("<Button-3>", lambda e: row["sess"] and
                    open_session_folder(row["sess"], name_lbl))
            w_.bind("<Button-2>", lambda e: row["sess"] and
                    focus_terminal(row["sess"], name_lbl, maximize=True))
            w_.bind("<Enter>", lambda e: hover_enter(row))
            w_.bind("<Leave>", lambda e: hover_leave(row))
        return row

    def _hide_row(row):
        row["r1"].pack_forget()
        row["r2"].pack_forget()
        row["visible"] = False

    def render_sessions(sessions):
        if not sessions:
            for row in sess_rows:
                if row["visible"]:
                    _hide_row(row)
            if sess_empty["lbl"] is None:
                sess_empty["lbl"] = tk.Label(sess_container,
                                             text=tr("no_sessions"),
                                             bg=BG_CARD, fg=FG_DIM,
                                             font=(FONT, 9))
            if not sess_empty["lbl"].winfo_ismapped():
                sess_empty["lbl"].pack(anchor="w", padx=10, pady=(3, 0))
            return
        if sess_empty["lbl"] is not None and sess_empty["lbl"].winfo_ismapped():
            sess_empty["lbl"].pack_forget()
        while len(sess_rows) < len(sessions):
            sess_rows.append(_make_sess_row())
        for i, row in enumerate(sess_rows):
            if i >= len(sessions):
                if row["visible"]:
                    _hide_row(row)
                continue
            s = sessions[i]
            row["sess"] = s
            col = ST_COLOR.get(s["status"], FG_DIM)
            dot = "○" if s["status"] in ("standby", "closed") else "●"
            name = session_label(s)
            m = int(s["idle_min"])
            if s.get("closed_at"):               # recently-closed row: the
                dt_ = datetime.fromtimestamp(s["closed_at"])   # close moment
                state = "✕ " + (f"{dt_:%H:%M}"
                                if dt_.date() == datetime.now().date()
                                else f"{dt_:%d.%m %H:%M}")
            elif s["status"] == "standby":
                state = tr("idle_m", m=m) if m < 60 else tr("idle_h", h=m // 60)
            elif s["status"] == "closed":
                state = (tr("closed_m", m=m) if m < 60
                         else tr("closed_h", h=m // 60))
            else:
                state = tr(ST_LABEL[s["status"]])
            ident = cfg.get("dot_mode", "status") == "identity"
            if s.get("closed_at"):
                # a closed row's status is always "closed", so its gray dot
                # said nothing — wear the session's /color (or its assigned
                # palette color) instead, whatever the F4 mode
                dot_fg = s.get("color_hex") or col
            else:
                dot_fg = (s.get("color_hex") or col) if ident else col
            row["dot"].config(text=dot, fg=dot_fg)
            row["name"].config(text=name, fg=FG if ident else col)
            row["state"].config(text=state, fg=col)
            row["tok"].config(text=f"{fmt_tok(s['tokens'])} tok · ")
            if s.get("closed_at"):
                # closed rows: the project folder (+ how much context was
                # left) beats the id at telling old sessions apart
                left2 = s.get("folder") or s["project"][:22]
                if s.get("ctx_left") is not None:
                    pct_ = f"{s['ctx_left']:.0f}"
                    left2 += (" · " + tr("si_context").lower() + " "
                              + tr("ctx_left", p=pct_))
                row["id"].config(text=left2)
            else:
                row["id"].config(text=tr("id_hint", id=s["id"][:18]))
            row["model"].config(text=s["models"])
            if not row["visible"]:
                # hidden rows are always a suffix of the pool, so re-packing
                # in index order keeps the visual order intact
                row["r1"].pack(fill="x", padx=10, pady=(3, 0))
                row["r2"].pack(fill="x", padx=10)
                row["visible"] = True

    # ---------- active ⇄ idle view + peon notifications ----------
    sess_state = {"mode": "active", "active": [], "idle": [], "closed": [],
                  "prev": {}}
    usage_note = {"th": None}   # last notified usage threshold
    endwarn = {"reset_at": None, "fired": set()}   # window-end warnings

    def update_sessions_card():
        act, idl = sess_state["active"], sess_state["idle"]
        cls = sess_state["closed"]
        if sess_state["mode"] == "active":       # toggle previews the NEXT view
            sess_hdr.config(text=tr("sess_card", n=len(act)))
            sess_toggle.config(text=tr("toggle_idle", n=len(idl)))
            render_sessions(act[:4])
        elif sess_state["mode"] == "idle":
            sess_hdr.config(text=tr("idle_card", n=len(idl)))
            sess_toggle.config(text=tr("toggle_closed", n=len(cls)))
            render_sessions(idl)
        else:
            sess_hdr.config(text=tr("closed_card", n=len(cls)))
            sess_toggle.config(text=tr("toggle_active", n=len(act)))
            render_sessions(cls)

    def toggle_sessions():
        order = ("active", "idle", "closed")
        sess_state["mode"] = order[(order.index(sess_state["mode"]) + 1)
                                   % len(order)]
        update_sessions_card()
    sess_toggle.bind("<Button-1>", lambda e: (toggle_sessions(), "break")[1])

    def beep():
        if not cfg.get("notify_sound", True):
            return
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass

    toast_slots = set()

    def show_toast(project, body_txt, color, on_click=None):
        """Peon-style popup, bottom-right of the app's monitor, auto-dismiss.
        Slots are allocated lowest-free (not len()), so a new toast can never
        be drawn on top of a live one after an earlier one closed. Clicking
        runs on_click (e.g. jump to the terminal), then dismisses."""
        if not cfg.get("notifications", True):
            return
        try:
            t = tk.Toplevel(root)
            t.overrideredirect(True)
            t.attributes("-topmost", True)
            t.configure(bg=color)
            inner = tk.Frame(t, bg=TOAST_BG)
            inner.pack(fill="both", expand=True, padx=(4, 1), pady=1)
            tk.Label(inner, text=f"✳ {project[:28]}", bg=TOAST_BG, fg=color,
                     font=(FONT, 10, "bold")).pack(anchor="w", padx=10, pady=(6, 0))
            tk.Label(inner, text=body_txt, bg=TOAST_BG, fg=FG,
                     font=(FONT, 9)).pack(anchor="w", padx=10, pady=(0, 7))
            t.update_idletasks()
            tw = max(int(230 * UI), t.winfo_reqwidth())
            th = t.winfo_reqheight()
            try:
                import ctypes
                wa = _work_area_for(
                    ctypes.windll.user32.GetParent(root.winfo_id()))
            except Exception:
                wa = None
            right, bottom = ((wa[2], wa[3]) if wa else
                             (root.winfo_screenwidth(),
                              root.winfo_screenheight() - int(60 * UI)))
            slot = 0
            while slot in toast_slots:
                slot += 1
            toast_slots.add(slot)
            m = int(12 * UI)
            t.geometry(f"{tw}x{th}+{right - tw - m}"
                       f"+{bottom - m - (slot + 1) * (th + int(8 * UI))}")

            def close(_=None):
                toast_slots.discard(slot)
                try:
                    t.destroy()
                except Exception:
                    pass

            def clicked(_=None):
                if on_click is not None:
                    try:
                        on_click()
                    except Exception:
                        pass
                close()
            t.bind("<Button-1>", clicked)
            inner.bind("<Button-1>", clicked)
            for ch in inner.winfo_children():
                ch.bind("<Button-1>", clicked)
            t.after(8000, close)
        except Exception:
            pass

    def check_transitions(sessions):
        """Fire a toast when a working terminal delivers its answer or gets
        blocked waiting for the user's approval."""
        prev = sess_state["prev"]
        for s in sessions:
            old, new = prev.get(s["id"]), s["status"]
            if old is not None and old != new:
                if new == "answered" and old in ("thinking", "needs_you"):
                    show_toast(s["project"], tr("toast_answered"),
                               ST_COLOR["answered"],
                               on_click=lambda s=s: focus_terminal(s))
                    beep()
                elif new == "needs_you" and old == "thinking":
                    show_toast(s["project"], tr("toast_needs"),
                               ST_COLOR["needs_you"],
                               on_click=lambda s=s: focus_terminal(s))
                    beep()
            prev[s["id"]] = new
        live = {s["id"] for s in sessions}
        for sid in [k for k in prev if k not in live]:
            del prev[sid]

    def poll_status():
        """Cheap 5s tail-read of the active sessions only, so colors and
        notifications react fast without redoing the full 30s refresh."""
        try:
            changed = False
            reg = read_session_registry()
            for s in sess_state["active"]:
                new = session_status(s["file"],
                                     (reg.get(s["id"]) or {}).get("status"))
                if new is None:         # transient read error: keep last
                    continue
                if new != s["status"]:
                    s["status"], changed = new, True
            if changed:
                check_transitions(sess_state["active"])
                if sess_state["mode"] == "active":
                    update_sessions_card()
        except Exception:
            pass
        root.after(STATUS_POLL_SECONDS * 1000, poll_status)

    refresh_state = {"busy": False}

    def refresh(manual=False):
        """Kick off a stats refresh on a worker thread. compute_stats does
        network I/O (8s timeout), a transcript scan and a process sweep —
        far too heavy for the Tk main thread. All widget updates happen back
        on the main thread in apply_stats, and the timer chain is re-armed
        in a finally so no failure can ever kill the auto-refresh loop."""
        if refresh_state["busy"]:
            if manual:
                # honor the click when the in-flight refresh completes
                refresh_state["pending_manual"] = True
            else:
                arm_next_refresh()          # keep the chain alive, skip a tick
            return
        refresh_state["busy"] = True
        if manual:
            _official_cache["ts"] = 0

        def work():
            try:
                st, err = compute_stats(), None
            except Exception as ex:
                st, err = None, ex

            def done():
                refresh_state["busy"] = False
                try:
                    if err is not None:
                        set_footer(f"{tr('error')}: {err}")
                    else:
                        try:
                            apply_stats(st)
                        except Exception as ex2:
                            set_footer(f"{tr('error')}: {ex2}")
                finally:
                    arm_next_refresh()
                    if refresh_state.pop("pending_manual", None):
                        root.after(0, lambda: refresh(manual=True))
            try:
                root.after(0, done)
            except Exception:                # Tk gone (shutdown mid-fetch)
                refresh_state["busy"] = False
        try:
            threading.Thread(target=work, daemon=True).start()
        except Exception as ex:              # can't start new thread
            refresh_state["busy"] = False
            set_footer(f"{tr('error')}: {ex}")
            arm_next_refresh()

    def apply_stats(st):
        # tool detection status
        tools = st.get("tools") or {}
        h1.config(text=f"claude-monitor · "
                       f"{tr('installed') if tools.get('monitor') else tr('not_installed')}",
                  fg=GOOD if tools.get("monitor") else FG_DIM)
        h2.config(text=f"ccstatusline · "
                       f"{tr('configured') if tools.get('statusline') else tr('not_configured')}",
                  fg=GOOD if tools.get("statusline") else FG_DIM)
        h3.config(text=f"ccusage · "
                       f"{tr('node_ok') if tools.get('node') else tr('node_missing')}",
                  fg=GOOD if tools.get("node") else WARN)

        acc = st.get("account")
        if acc:
            acc_email.config(text=acc["email"][:34], fg=FG)
            acc_plan.config(text=acc["role"] or "")
            acc_org.config(text=acc["org"][:26] if acc["org"] else tr("personal"))
            acc_uuid.config(text=("…" + acc["uuid"][-12:]) if acc["uuid"] else "")
        else:
            acc_email.config(text=tr("not_logged"), fg=FG_DIM)
            acc_org.config(text=tr("run_login"))

        if not st.get("ok"):
            blk_main.config(text=tr("no_data"), fg=FG_DIM)
            blk_sub.config(text=tr("run_once"))
            set_footer(f"{CLAUDE_DIR} — {tr('empty_dir')}")
            return

        b = st["block"]
        src = (b or {}).get("source")
        if src == "official_cached":
            tag = tr("official_cached")
        elif src == "official":     # keyed on the BLOCK's source: an OK API
            tag = tr("official_tag")  # reply w/o five_hour is still local data
        else:
            tag = tr("local_tag", err=st["official_error"] or tr("no_data"))
        blk_hdr.config(text=tr("block_card") + "  ·  " + tag)
        if b:
            if b["pct"] is not None:
                col = pct_color(b["pct"])
                blk_main.config(text=f"{b['pct']:.0f}%"
                                     + (f" · {fmt_tok(b['tokens'])} tok"
                                        if b["tokens"] else ""), fg=col)
                bw = bar_bg.winfo_width() or (W - 2 * pad - 20)
                bar_fg.config(bg=col)
                bar_fg.place_configure(width=int(bw * min(b["pct"], 100) / 100))
            else:
                blk_main.config(text=f"{fmt_tok(b['tokens'])} tok", fg=FG)
                bar_fg.place_configure(width=0)
            blk_reset.config(text=tr("reset", t=f"{b['reset_at']:%H:%M}")
                                  if b["reset_at"] else "")
            blk_sub.config(text=tr("left", t=fmt_time_left(b["mins_left"]))
                                if b["mins_left"] is not None else "")
            blk_burn.config(text=f"{fmt_tok(int(b['burn_per_min']))}/min"
                                 if b["burn_per_min"] else "")
        else:
            blk_main.config(text=tr("idle"), fg=FG_DIM)
            blk_reset.config(text="")
            bar_fg.place_configure(width=0)
            blk_sub.config(text=tr("first_req"))
            blk_burn.config(text="")

        # usage toasts: every 5% consumed; above 90%, every 1%. Granularity
        # is bounded by OFFICIAL_REFRESH (the API updates at most every 5 min).
        if b and b.get("pct") is not None:
            p = b["pct"]
            th = int(p // 5) * 5 if p < 90 else 90 + int(p - 90)
            last = usage_note["th"]
            if last is None or th < last:
                usage_note["th"] = th       # startup baseline / window reset
            elif th > last:
                usage_note["th"] = th
                if cfg.get("notify_usage", True):
                    show_toast(tr("block_card"),
                               tr("toast_usage", p=int(round(p))),
                               pct_color(p))
                    beep()

        # window-end warnings: one toast at 30, 15 and 5 minutes before the
        # 5h window resets. Tracking is keyed to reset_at, so a new window
        # re-arms all three automatically.
        if (b and b.get("mins_left") is not None and b.get("reset_at")
                and cfg.get("notify_window_end", True)):
            if endwarn["reset_at"] != b["reset_at"]:
                endwarn["reset_at"] = b["reset_at"]
                endwarn["fired"] = set()
            due = [t for t in (30, 15, 5) if b["mins_left"] <= t]
            if any(t not in endwarn["fired"] for t in due):
                endwarn["fired"].update(due)     # one toast, not a backlog
                pct_txt = (str(int(round(b["pct"])))
                           if b.get("pct") is not None else "?")
                show_toast(tr("block_card"),
                           tr("toast_endwarn", m=int(b["mins_left"]),
                              p=pct_txt),
                           BAD if b["mins_left"] <= 5 else WARN)
                beep()

        w = st["week"]
        if w["pct"] is not None:
            col = pct_color(w["pct"])
            wk_main.config(text=f"{w['pct']:.0f}%", fg=col)
            ww = wbar_bg.winfo_width() or (W - 2 * pad - 20)
            wbar_fg.config(bg=col)
            wbar_fg.place_configure(width=int(ww * min(w["pct"], 100) / 100))
            if w["reset_at"]:
                mins = max(0, (w["reset_at"] - st["now"]).total_seconds() / 60)
                wk_reset.config(text=tr(
                    "reset", t=f"{_dow(w['reset_at'])} {w['reset_at']:%H:%M}"))
                wk_sub.config(text=tr("left", t=fmt_time_left(mins)))
            else:                       # don't leave a stale countdown behind
                wk_reset.config(text="")
                wk_sub.config(text="")
        else:
            wk_main.config(text=f"{fmt_tok(w['tokens'])} tok", fg=FG)
            wbar_fg.place_configure(width=0)
            wk_reset.config(text=tr("week_local"))
            wk_sub.config(text="")
        wk_right.config(text=f"{fmt_tok(w['tokens'])} tok · ~${w['cost']:.2f}")

        # per-model weekly split. Fable, in order of data quality:
        #   official API bucket > local transcript estimate > a true "0%"
        #   (API replied, no bucket, no local Fable usage) > "—" (no data
        #   at all — never claim 0% when we simply don't know)
        parts = []
        if w.get("opus_pct") is not None:
            parts.append(f"Opus {w['opus_pct']:.0f}%")
        if w.get("sonnet_pct") is not None:
            parts.append(f"Sonnet {w['sonnet_pct']:.0f}%")
        wk_models.config(text=" · ".join(parts))
        fp_ = w.get("fable_pct")
        if fp_ is not None and fp_ > 0:
            wk_fable.config(text=f"Fable {fp_:.0f}%", fg=pct_color(fp_))
        elif w.get("fable_local_tok"):
            txt = tr("fable_local", p=f"{w['fable_local_share']:.0f}",
                     t=fmt_tok(w["fable_local_tok"]))
            if parts:               # both sides present: keep the row narrow
                txt = txt.split(" · ")[0]
            wk_fable.config(text=txt, fg=FG)
        elif w.get("official_ok"):
            wk_fable.config(text=tr("fable_zero"), fg=FG_DIM)
        else:
            wk_fable.config(text="Fable —", fg=FG_DIM)

        sess_state["active"] = st["sessions"]
        sess_state["idle"] = st.get("idle_sessions") or []
        sess_state["closed"] = st.get("closed_sessions") or []
        reg = read_session_registry()
        for s_ in sess_state["active"]:
            # the worker's status snapshot can be seconds old by now; a stale
            # value would roll prev[] back and make the 5s poll re-fire the
            # SAME answered/needs-you toast. Re-read on the main thread (one
            # cheap 64KB tail per active session — same cost as one poll tick).
            fresh = session_status(s_["file"],
                                   (reg.get(s_["id"]) or {}).get("status"))
            if fresh is not None:
                s_["status"] = fresh
            elif s_["status"] is None:  # transient read error: keep the last
                s_["status"] = sess_state["prev"].get(s_["id"], "thinking")
        check_transitions(sess_state["active"])
        update_sessions_card()

        t, tt = st["today"], st["total"]
        today_l.config(text=f"{tr('today')}: {fmt_tok(t['tokens'])} tok · "
                            f"{t['msgs']} {tr('replies')}")
        today_r.config(text=tr("equiv", c=f"{t['cost']:.2f}"))
        total_l.config(text=f"{tr('total')}: {fmt_tok(tt['tokens'])} tok")
        total_r.config(text=f"{len(tt['sessions'])} {tr('sessions_w')} · "
                            f"~${tt['cost']:.0f}")

        last_stats["st"] = st
        mini_update(st)

        set_footer(tr("updated", t=f"{datetime.now():%H:%M:%S}",
                      d=f"{st['first_day']:%d.%m.%Y}"))

    root.update_idletasks()
    root.minsize(W, 1)
    enable_taskbar()
    setup_tray()
    root.protocol("WM_DELETE_WINDOW", quit_app)   # taskbar Close / Alt+F4
    set_footer("…")
    root.after(50, refresh)         # paint first, then load (no frozen window)
    root.after(STATUS_POLL_SECONDS * 1000, poll_status)
    poll_status_page()
    tick_footer()
    if cfg.get("widget_shown"):
        root.after(200, mini_show)
    try:
        root.mainloop()
    finally:
        # the pystray win32 thread is NON-daemon: without stop() the process
        # would hang forever after mainloop exits, whatever the exit path
        try:
            if tray["icon"]:
                tray["icon"].stop()
        except Exception:
            pass


# ----------------------------------------------------------------------

if __name__ == "__main__":
    load_config()  # sets LANG
    # console output carries titles / glyphs (✳, —) that a cp1252 console
    # can't encode; never let a print() crash a CLI mode
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if "--version" in sys.argv:
        msg = f"Claude Usage Widget v{APP_VERSION}"
        try:
            print(msg)
        except Exception:
            pass
        # the packaged exe is a GUI-subsystem binary: print() goes nowhere,
        # so show a small dialog instead of silently exiting
        if os.name == "nt" and (getattr(sys, "frozen", False)
                                or sys.stdout is None):
            try:
                import ctypes
                ctypes.windll.user32.MessageBoxW(None, msg,
                                                 "Claude Usage Widget", 0x40)
            except Exception:
                pass
    elif "--grid" in sys.argv:
        # same as ▦ / F7, scriptable: --monitor N overrides the config,
        # --dry-run prints the planned grid without moving anything
        cfg = load_config()
        mon = cfg["grid_monitor"]
        if "--monitor" in sys.argv:
            try:
                mon = int(sys.argv[sys.argv.index("--monitor") + 1])
            except (IndexError, ValueError):
                print("usage: --grid [--monitor N] [--dry-run]")
                sys.exit(2)
        glide = cfg["grid_glide"]
        if "--glide" in sys.argv:
            try:
                glide = sys.argv[sys.argv.index("--glide") + 1]
            except IndexError:
                glide = "arc"
            if glide not in ("off", "line", "arc"):
                print("usage: --grid [--monitor N] [--glide off|line|arc]"
                      " [--fx|--no-fx] [--dry-run]")
                sys.exit(2)
        fx = (bool(cfg["grid_fx"]) or "--fx" in sys.argv) \
            and "--no-fx" not in sys.argv
        res = grid_terminals(mon, cfg["grid_cols"], cfg["grid_gap"],
                             recent_session_files(),
                             dry_run="--dry-run" in sys.argv,
                             glide=glide, fx=fx)
        err = res["error"]
        if isinstance(err, tuple):
            print(f"claudew: monitor {err[1]} not found ({err[2]} connected)")
            sys.exit(1)
        if err == "none":
            print("claudew: no Claude Code terminal windows found")
            sys.exit(1)
        if err:
            print(f"claudew: {err}")
            sys.exit(1)
        print(f"Grid {res['cols']}x{res['rows']} on monitor {res['monitor']}"
              f" ({res['monitor_name']}), {res['n']} window(s)"
              f"{' — dry run, nothing moved' if '--dry-run' in sys.argv else ''}")
        for row, col, title in res["placed"]:
            print(f"  [{row},{col}] ok      {title}")
        for title, why in res["failed"]:
            print(f"  FAILED  {title}  ({why})")
        if res["failed"]:
            print(f"claudew: {res['ok']}/{res['n']} verified, "
                  f"{len(res['failed'])} problem(s)")
            sys.exit(1)
        print(f"claudew: all {res['n']} windows verified in place")
    elif "--stats" in sys.argv or "--stats-full" in sys.argv:
        st = compute_stats()
        # --stats masks identifiers so the output is safe to paste in a bug
        # report; --stats-full keeps everything (local debugging)
        if "--stats-full" not in sys.argv:
            acc = st.get("account")
            if acc:
                def mask(s):
                    return (s[:2] + "***@" + s.split("@")[-1]
                            if "@" in s else s)
                email = acc.get("email") or ""
                acc["email"] = mask(email) if email else "***"
                acc["org"] = mask(acc.get("org") or "")
                acc["uuid"] = "…" + (acc.get("uuid") or "")[-4:]
            for s in ((st.get("sessions") or []) + (st.get("idle_sessions") or [])
                      + (st.get("closed_sessions") or [])):
                s["id"] = s["id"][:8] + "…"
                s.pop("file", None)

        def default(o):
            if isinstance(o, datetime):
                return o.isoformat()
            if isinstance(o, set):
                return sorted(o)
            return str(o)
        print(json.dumps(st, indent=2, default=default, ensure_ascii=False))
    else:
        run_ui()
