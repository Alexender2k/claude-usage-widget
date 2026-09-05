# -*- coding: utf-8 -*-
"""
Claude Usage Widget — data layer (no tkinter).

Paths and config, i18n, the official usage API + status page + ccusage
fetchers, incremental transcript parsing, session status / info, the
session -> terminal-window mapping, the terminal-grid orchestration and
compute_stats(). Everything the UI shows comes from here; the CLI modes
(--stats, --grid) use it without a window. Imports claude_usage_win32.
"""

import json
import os
import re
import sys
import glob
import time
import shutil
import threading
import subprocess
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from claude_usage_win32 import (_enum_windows, _grid_api, _is_cloaked,
    _place_verified, _thread_dpi_restore, _thread_dpi_v2, _win_class,
    glide_all, grid_layout, list_monitors, play_grid_fx)

# ----------------------------------------------------------------------
#  PATHS — everything lives next to the script / exe
# ----------------------------------------------------------------------

if getattr(sys, "frozen", False):          # PyInstaller .exe
    APP_DIR = Path(sys.executable).parent
else:
    APP_DIR = Path(__file__).resolve().parent

CONFIG_FILE = APP_DIR / "claude_widget_config.json"
FALLBACK_CONFIG = Path.home() / ".claude_widget_config.json"  # if APP_DIR is read-only
STATE_FILE = APP_DIR / "claude_widget_state.json"             # remembered 5h window
FALLBACK_STATE = Path.home() / ".claude_widget_state.json"
CACHE_FILE = APP_DIR / "claude_widget_cache.pkl"    # parsed-transcript cache
FALLBACK_CACHE = Path.home() / ".claude_widget_cache.pkl"

ICON_NAME = "claude_usage_widget.ico"


def _icon_path():
    """Icon lives next to the script/exe; PyInstaller --onefile extracts
    bundled data to sys._MEIPASS."""
    for base in (getattr(sys, "_MEIPASS", None), APP_DIR):
        if base:
            p = Path(base) / ICON_NAME
            if p.exists():
                return p
    return None

CONFIG_HOME = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
CLAUDE_DIR = CONFIG_HOME / "projects"
CREDENTIALS_FILE = CONFIG_HOME / ".credentials.json"
SETTINGS_FILE = CONFIG_HOME / "settings.json"
SESSIONS_DIR = CONFIG_HOME / "sessions"      # live registry of open sessions
# Claude Code keeps .claude.json inside CLAUDE_CONFIG_DIR when that is set
CLAUDE_JSON = (Path(os.environ["CLAUDE_CONFIG_DIR"]) / ".claude.json"
               if os.environ.get("CLAUDE_CONFIG_DIR")
               else Path.home() / ".claude.json")

REFRESH_SECONDS = 30      # UI / local data refresh
OFFICIAL_REFRESH = 300    # official API: max once per 5 min (anti-429)
CCUSAGE_REFRESH = 600     # ccusage rerun: max once per 10 min
CCUSAGE_VERSION = "20.0.14"   # pinned npm version (supply-chain hygiene)
ACTIVE_MINUTES = 10       # a session is "active" if it wrote in the last N min
IDLE_HOURS = 24           # idle list: sessions that wrote in the last N hours
CLOSED_DAYS = 7           # "recently closed" list: closed in the last N days
BLOCK_HOURS = 5
STATUS_POLL_SECONDS = 5   # fast re-check of active session status (cheap tail read)
PENDING_TOOL_SECS = 60    # assistant tool_use older than this => likely waiting
                          # for YOUR approval (or a very long-running tool)
APP_VERSION = "4.4.0"     # single source of truth (version_info.txt mirrors it)
STATUSPAGE_REFRESH = 60   # status.claude.com poll: once per minute
STATUSPAGE_URL = "https://status.claude.com"
KOFI_URL = "https://ko-fi.com/alexandrudraghici"

# Indicative USD prices / 1M input/output tokens (estimates only; cache
# write = 1.25x input, cache read = 0.1x input). VERSION-aware: Opus 4.5
# cut Opus from 15/75 to 5/25 and Sonnet 5 cut Sonnet from 3/15 to 2/10 —
# pricing by family alone overcounted heavy Opus 4.8/5 use by ~3x.
def _model_prices(model):
    m = (model or "").lower()
    if "fable" in m or "mythos" in m:
        i, o = 10.0, 50.0
    elif "haiku" in m:
        i, o = 1.0, 5.0
    elif "opus" in m:
        g = re.search(r"opus-(\d+)(?:-(\d+))?", m)
        major = int(g.group(1)) if g else 5
        minor = int(g.group(2) or 0) if g else 0
        if minor >= 1000:                    # a date suffix, not a version
            minor = 0
        i, o = (15.0, 75.0) if (major, minor) < (4, 5) else (5.0, 25.0)
    elif "sonnet-5" in m:
        i, o = 2.0, 10.0
    else:                                    # sonnet family and unknowns
        i, o = 3.0, 15.0
    return {"in": i, "out": o, "cache_w": i * 1.25, "cache_r": i * 0.1}


_price_cache = {}

DEFAULT_CONFIG = {"x": 100, "y": 100, "always_on_top": True,
                  "opacity": 0.96, "language": "en", "show_in_taskbar": True,
                  "notifications": True, "notify_sound": True,
                  "notify_usage": True, "notify_window_end": True,
                  "refresh_seconds": 30, "status_indicator": True,
                  "theme": 0, "widget_shown": False, "widget_scale": 1.0,
                  "widget_x": None, "widget_y": None, "widget_pinned": True,
                  "widget_lo": 60, "widget_hi": 85,
                  # terminal grid: monitor 0 = the widget's own monitor,
                  # else 1-based left-to-right; cols 0 = auto (aspect-aware)
                  "grid_monitor": 0, "grid_cols": 0, "grid_gap": 8,
                  # how windows travel to their grid cells: "off" = teleport
                  # (the default, as before), "line" = straight glide,
                  # "arc" = the claudew ninja flight; grid_fx = the overlay
                  "grid_glide": "off", "grid_fx": False,
                  # system-wide hotkey that triggers the grid ("" = none)
                  "grid_hotkey": "",
                  # mini-gauge center value: right-click cycles 5h/fable/7d
                  "gauge_view": "5h",
                  # session rows: "title" (AI conversation title, like the
                  # terminal title) or "folder" (project folder); F3 toggles
                  "session_label": "title",
                  # dot in front of a session: "status" (thinking / needs
                  # you / answered) or "identity" (the session's /color);
                  # F4 toggles
                  "dot_mode": "status"}

CMD_MONITOR = "pip install claude-monitor && claude-monitor"
CMD_STATUSLINE = "npx -y ccstatusline@latest"

# ----------------------------------------------------------------------
#  i18n — default English; switch via "language" in the config file
# ----------------------------------------------------------------------

LANGS = {
    "en": {
        "acct_card": "ACCOUNT  (read from ~/.claude.json)",
        "not_logged": "not logged in",
        "run_login": "run /login in Claude Code",
        "personal": "personal account",
        "block_card": "5-HOUR WINDOW",
        "official_tag": "OFFICIAL ANTHROPIC ✓",
        "official_cached": "OFFICIAL ANTHROPIC ✓ · last known",
        "local_tag": "local estimate ({err})",
        "idle": "Idle",
        "first_req": "first request starts a new window",
        "left": "{t} left",
        "reset": "reset {t}",
        "week_card": "7-DAY WINDOW",
        "week_local": "last 7 days (local)",
        "sess_card": "ACTIVE SESSIONS (TERMINAL) · {n}",
        "idle_card": "IDLE SESSIONS · {n}",
        "toggle_idle": "🖱 - ⇄ - idle: {n}",
        "toggle_active": "🖱 - ⇄ - active: {n}",
        "no_sessions": "none",
        "st_thinking": "thinking…",
        "st_needs": "needs you!",
        "st_answered": "answered ✓",
        "st_standby": "stand-by",
        "st_closed": "closed",
        "closed_m": "closed · {m}m",
        "closed_h": "closed · {h}h",
        "toast_answered": "answer ready",
        "toast_needs": "waiting for your approval",
        "toast_usage": "{p}% of the 5-hour window used",
        "term_notfound": "terminal not found",
        "tray_show": "Show widget",
        "tray_exit": "Exit",
        "settings_title": "SETTINGS",
        "set_opacity": "Opacity",
        "set_ontop": "Always on top",
        "set_taskbar": "Show in taskbar",
        "set_notif": "Toast notifications",
        "set_sound": "Notification sound",
        "set_usage": "Usage alerts (every 5% / 1% past 90%)",
        "set_endwarn": "Window-end warnings (30/15/5 min)",
        "toast_endwarn": "5h window ends in {m} min · {p}% used",
        "set_status": "Claude status indicator (status.claude.com)",
        "stat_operational": "operational",
        "stat_degraded": "degraded",
        "stat_partial": "partial outage",
        "stat_major": "major outage",
        "stat_maint": "maintenance",
        "stat_unknown": "status unknown",
        "theme_changed": "theme: {name}",
        "set_widget": "Desktop mini-widget",
        "set_widget_show": "Show mini-widget",
        "set_widget_lo": "Green below %",
        "set_widget_hi": "Red above %",
        "set_widget_hint": "Drag to move · Ctrl+wheel resize · Esc/× hides it",
        "set_refresh": "Refresh interval",
        "set_lang": "Language",
        "restart_note": "language applies after restart",
        "idle_m": "idle {m}m",
        "idle_h": "idle {h}h",
        "id_hint": "id: {id}…  (2×click = copy)",
        "copied": "copied ✓",
        "copied_term": "copied ✓ — paste in terminal",
        "stats_card": "STATISTICS",
        "today": "Today",
        "total": "Total",
        "replies": "replies",
        "equiv": "~${c} equiv.",
        "sessions_w": "sessions",
        "tools_card": "TOOLS  (click = copy command)",
        "tool_monitor": "Live monitor in terminal",
        "tool_statusline": "Statusline in Claude Code",
        "tool_ext": "Extended view (7 days)",
        "installed": "installed ✓",
        "not_installed": "not installed",
        "configured": "configured ✓",
        "not_configured": "not configured",
        "node_ok": "Node ✓",
        "node_missing": "Node.js missing",
        "ccusage_loading": "running ccusage… (first run ~1 min)",
        "ccusage_nodata": "no data",
        "updated": "updated {t} · history since {d}",
        "next_in": "⟳ {s}s",
        "no_data": "No data",
        "run_once": "run Claude Code at least once",
        "empty_dir": "empty / missing",
        "error": "error",
        "err_no_creds": "no credentials (run /login in Claude Code)",
        "err_token": "token expired — open Claude Code once",
        "err_rate": "API rate-limited, will retry",
        "err_offline": "offline ({e})",
        "err_npx": "npx missing — install Node.js (nodejs.org)",
        "err_timeout": "timeout — first run downloads the package, retry",
        "day_suffix": "d",
        "dow": "Mon Tue Wed Thu Fri Sat Sun",
        "sect_notif": "Notifications",
        "fable_zero": "Fable usage: 0%",
        "fable_local": "Fable ≈{p}% of tokens · {t}",
        "donate": "☕ Buy me a coffee",
        "set_autostart": "Start with Windows",
        "set_grid": "Terminal grid",
        "set_grid_monitor": "Monitor",
        "grid_mon_same": "widget's monitor",
        "set_grid_cols": "Columns",
        "grid_auto": "0 = auto",
        "set_grid_gap": "Gap px",
        "set_grid_hint": "▦ / F7 / tray menu: snap every Claude Code terminal"
                         " into a grid on that monitor. Tabs inside one Windows"
                         " Terminal window count as one window.",
        "grid_title": "TERMINAL GRID",
        "grid_done": "{n} terminals · {c}×{r} grid · monitor {m}",
        "grid_partial": "{ok}/{n} placed · failed: {t}",
        "grid_none": "no Claude Code terminals found",
        "si_title": "SESSION STATUS",
        "si_version": "Claude Code",
        "si_id": "Session ID",
        "si_cwd": "Directory",
        "si_branch": "Git branch",
        "si_model": "Model",
        "si_perm": "Permissions",
        "si_login": "Login",
        "si_time": "Started / last",
        "si_activity": "Activity",
        "si_status": "Status",
        "si_prompt": "Last prompt",
        "si_hint": "click = copy ID · right-click = open folder · middle-click = terminal (maximized) · hover = this panel · F3 = names ⇄ folders",
        "label_titles": "session names",
        "label_folders": "project folders",
        "label_mode": "labels: {m}",
        "folder_missing": "folder not found",
        "st_shell": "shell",
        "dot_status": "status colors",
        "dot_identity": "session colors (/color)",
        "dot_mode": "dots: {m}",
        "si_name": "Session name",
        "si_color": "Color",
        "si_bridge": "Remote session",
        "si_memory": "Memory files",
        "si_mcp": "MCP servers",
        "si_settings": "Settings",
        "si_terminal": "Terminal",
        "si_none": "none",
        "si_lines": "lines",
        "si_limits": "Rate limits",
        "si_cache": "Prompt cache",
        "si_hit": "hit",
        "si_recached": "re-cached",
        "si_managed": "managed",
        "grid_nomon": "monitor {m} not found ({n} connected)",
        "grid_busy": "grid already running",
        "set_glide": "Flight",
        "glide_off": "instant",
        "glide_line": "straight",
        "glide_arc": "arc (ninja)",
        "set_fx": "Overlay show while snapping",
        "rename_done": "{n} terminals → project folder",
        "set_hotkey": "Global shortcut",
        "hotkey_hint": "e.g. ctrl+alt+g · empty = off",
        "hotkey_ok": "active ✓",
        "hotkey_bad": "invalid or already in use",
        "closed_card": "RECENTLY CLOSED · {n}",
        "toggle_closed": "🖱 - ⇄ - closed: {n}",
        "si_context": "Context",
        "ctx_left": "~{p}% free",
        "hotkey_off": "off",
        "tray_grid": "Grid terminals",
        "tray_grid_mon": "Grid → monitor {m}",
    },
    "ro": {
        "acct_card": "CONT  (citit din ~/.claude.json)",
        "not_logged": "nelogat",
        "run_login": "rulează /login în Claude Code",
        "personal": "cont personal",
        "block_card": "FEREASTRA DE 5 ORE",
        "official_tag": "OFICIAL ANTHROPIC ✓",
        "official_cached": "OFICIAL ANTHROPIC ✓ · ultima valoare",
        "local_tag": "estimare locală ({err})",
        "idle": "Inactiv",
        "first_req": "prima cerere pornește o fereastră nouă",
        "left": "mai rămân {t}",
        "reset": "reset {t}",
        "week_card": "FEREASTRA DE 7 ZILE",
        "week_local": "ultimele 7 zile (local)",
        "sess_card": "SESIUNI ACTIVE (TERMINAL) · {n}",
        "idle_card": "SESIUNI INACTIVE · {n}",
        "toggle_idle": "🖱 - ⇄ - inactive: {n}",
        "toggle_active": "🖱 - ⇄ - active: {n}",
        "no_sessions": "niciuna",
        "st_thinking": "gândește…",
        "st_needs": "te așteaptă!",
        "st_answered": "a răspuns ✓",
        "st_standby": "stand-by",
        "st_closed": "închis",
        "closed_m": "închis · {m}m",
        "closed_h": "închis · {h}h",
        "toast_answered": "răspuns primit",
        "toast_needs": "așteaptă aprobarea ta",
        "toast_usage": "{p}% din fereastra de 5 ore consumat",
        "term_notfound": "terminalul nu a fost găsit",
        "tray_show": "Arată widget-ul",
        "tray_exit": "Ieșire",
        "settings_title": "SETĂRI",
        "set_opacity": "Opacitate",
        "set_ontop": "Mereu deasupra",
        "set_taskbar": "Vizibil în taskbar",
        "set_notif": "Notificări toast",
        "set_sound": "Sunet notificări",
        "set_usage": "Alerte consum (la 5% / 1% peste 90%)",
        "set_endwarn": "Avertizare final fereastră (30/15/5 min)",
        "toast_endwarn": "fereastra de 5h se închide în {m} min · {p}% consumat",
        "set_status": "Indicator status Claude (status.claude.com)",
        "stat_operational": "operațional",
        "stat_degraded": "performanță redusă",
        "stat_partial": "pană parțială",
        "stat_major": "pană majoră",
        "stat_maint": "mentenanță",
        "stat_unknown": "status necunoscut",
        "theme_changed": "temă: {name}",
        "set_widget": "Mini-widget desktop",
        "set_widget_show": "Arată mini-widget-ul",
        "set_widget_lo": "Verde sub %",
        "set_widget_hi": "Roșu peste %",
        "set_widget_hint": "Trage ca să-l muți · Ctrl+rotiță redimensionează"
                           " · Esc/× îl ascunde",
        "set_refresh": "Interval refresh",
        "set_lang": "Limbă",
        "restart_note": "limba se aplică după restart",
        "idle_m": "inactivă {m}m",
        "idle_h": "inactivă {h}h",
        "id_hint": "id: {id}…  (2×click = copiere)",
        "copied": "copiat ✓",
        "copied_term": "copiat ✓ — lipește în terminal",
        "stats_card": "STATISTICI",
        "today": "Azi",
        "total": "Total",
        "replies": "răspunsuri",
        "equiv": "~${c} echiv.",
        "sessions_w": "sesiuni",
        "tools_card": "UNELTE  (click = copiază comanda)",
        "tool_monitor": "Monitor live în terminal",
        "tool_statusline": "Statusline în Claude Code",
        "tool_ext": "Vizualizare extinsă (7 zile)",
        "installed": "instalat ✓",
        "not_installed": "neinstalat",
        "configured": "configurat ✓",
        "not_configured": "neconfigurat",
        "node_ok": "Node ✓",
        "node_missing": "Node.js lipsește",
        "ccusage_loading": "rulez ccusage… (prima rulare ~1 min)",
        "ccusage_nodata": "fără date",
        "updated": "actualizat {t} · istoric din {d}",
        "next_in": "⟳ {s}s",
        "no_data": "Fără date",
        "run_once": "rulează Claude Code măcar o dată",
        "empty_dir": "gol / inexistent",
        "error": "eroare",
        "err_no_creds": "fără credențiale (rulează /login în Claude Code)",
        "err_token": "token expirat — deschide Claude Code o dată",
        "err_rate": "API rate-limited, reîncerc",
        "err_offline": "offline ({e})",
        "err_npx": "npx lipsește — instalează Node.js (nodejs.org)",
        "err_timeout": "timeout — prima rulare descarcă pachetul, reîncearcă",
        "day_suffix": "z",
        "dow": "Lun Mar Mie Joi Vin Sâm Dum",
        "sect_notif": "Notificări",
        "fable_zero": "Utilizare Fable: 0%",
        "fable_local": "Fable ≈{p}% din tokens · {t}",
        "donate": "☕ Cumpără-mi o cafea",
        "set_autostart": "Pornește odată cu Windows",
        "set_grid": "Grid terminale",
        "set_grid_monitor": "Monitor",
        "grid_mon_same": "monitorul widget-ului",
        "set_grid_cols": "Coloane",
        "grid_auto": "0 = auto",
        "set_grid_gap": "Spațiu px",
        "set_grid_hint": "▦ / F7 / meniul din tray: aranjează toate terminalele"
                         " Claude Code într-un grid pe acel monitor. Tab-urile"
                         " dintr-o singură fereastră Windows Terminal contează"
                         " ca o singură fereastră.",
        "grid_title": "GRID TERMINALE",
        "grid_done": "{n} terminale · grid {c}×{r} · monitor {m}",
        "grid_partial": "{ok}/{n} plasate · eșuate: {t}",
        "grid_none": "niciun terminal Claude Code găsit",
        "si_title": "STATUS SESIUNE",
        "si_version": "Claude Code",
        "si_id": "ID sesiune",
        "si_cwd": "Director",
        "si_branch": "Branch git",
        "si_model": "Model",
        "si_perm": "Permisiuni",
        "si_login": "Cont",
        "si_time": "Început / ultima",
        "si_activity": "Activitate",
        "si_status": "Stare",
        "si_prompt": "Ultimul prompt",
        "si_hint": "click = copiază ID · right-click = deschide folderul · click-mijloc = terminal (maximizat) · hover = acest panou · F3 = nume ⇄ foldere",
        "label_titles": "nume sesiuni",
        "label_folders": "foldere proiect",
        "label_mode": "etichete: {m}",
        "folder_missing": "folderul nu există",
        "st_shell": "shell",
        "dot_status": "culori după status",
        "dot_identity": "culorile sesiunilor (/color)",
        "dot_mode": "buline: {m}",
        "si_name": "Nume sesiune",
        "si_color": "Culoare",
        "si_bridge": "Sesiune remote",
        "si_memory": "Fișiere memorie",
        "si_mcp": "Servere MCP",
        "si_settings": "Setări",
        "si_terminal": "Terminal",
        "si_none": "niciunul",
        "si_lines": "linii",
        "si_limits": "Limite de rată",
        "si_cache": "Prompt cache",
        "si_hit": "hit",
        "si_recached": "re-cache-uiți",
        "si_managed": "managed",
        "grid_nomon": "monitorul {m} nu există ({n} conectate)",
        "grid_busy": "gridul rulează deja",
        "set_glide": "Zbor",
        "glide_off": "instant",
        "glide_line": "linie",
        "glide_arc": "arc (ninja)",
        "set_fx": "Show overlay la aranjare",
        "rename_done": "{n} terminale → folderul proiectului",
        "set_hotkey": "Scurtătură globală",
        "hotkey_hint": "ex. ctrl+alt+g · gol = oprit",
        "hotkey_ok": "activă ✓",
        "hotkey_bad": "invalidă sau deja folosită",
        "closed_card": "ÎNCHISE RECENT · {n}",
        "toggle_closed": "🖱 - ⇄ - închise: {n}",
        "si_context": "Context",
        "ctx_left": "~{p}% liber",
        "hotkey_off": "oprită",
        "tray_grid": "Grid terminale",
        "tray_grid_mon": "Grid → monitor {m}",
    },
    "fr": {
        "acct_card": "COMPTE  (lu depuis ~/.claude.json)",
        "not_logged": "non connecté",
        "run_login": "lancez /login dans Claude Code",
        "personal": "compte personnel",
        "block_card": "FENÊTRE DE 5 HEURES",
        "official_tag": "OFFICIEL ANTHROPIC ✓",
        "official_cached": "OFFICIEL ANTHROPIC ✓ · dernière valeur",
        "local_tag": "estimation locale ({err})",
        "idle": "Inactif",
        "first_req": "la première requête ouvre une nouvelle fenêtre",
        "left": "{t} restant",
        "reset": "réinit. {t}",
        "week_card": "FENÊTRE DE 7 JOURS",
        "week_local": "7 derniers jours (local)",
        "sess_card": "SESSIONS ACTIVES (TERMINAL) · {n}",
        "idle_card": "SESSIONS INACTIVES · {n}",
        "toggle_idle": "🖱 - ⇄ - inactives : {n}",
        "toggle_active": "🖱 - ⇄ - actives : {n}",
        "no_sessions": "aucune",
        "st_thinking": "réflexion…",
        "st_needs": "action requise !",
        "st_answered": "répondu ✓",
        "st_standby": "en veille",
        "st_closed": "fermé",
        "closed_m": "fermé · {m}m",
        "closed_h": "fermé · {h}h",
        "toast_answered": "réponse prête",
        "toast_needs": "en attente de votre validation",
        "toast_usage": "{p}% de la fenêtre de 5h utilisés",
        "term_notfound": "terminal introuvable",
        "tray_show": "Afficher le widget",
        "tray_exit": "Quitter",
        "settings_title": "PARAMÈTRES",
        "set_opacity": "Opacité",
        "set_ontop": "Toujours au premier plan",
        "set_taskbar": "Afficher dans la barre des tâches",
        "set_notif": "Notifications toast",
        "set_sound": "Son des notifications",
        "set_usage": "Alertes d'usage (tous les 5% / 1% au-delà de 90%)",
        "set_endwarn": "Alertes de fin de fenêtre (30/15/5 min)",
        "toast_endwarn": "fenêtre 5h se termine dans {m} min · {p}% utilisés",
        "set_status": "Indicateur d'état Claude (status.claude.com)",
        "stat_operational": "opérationnel",
        "stat_degraded": "dégradé",
        "stat_partial": "panne partielle",
        "stat_major": "panne majeure",
        "stat_maint": "maintenance",
        "stat_unknown": "état inconnu",
        "theme_changed": "thème : {name}",
        "set_widget": "Mini-widget de bureau",
        "set_widget_show": "Afficher le mini-widget",
        "set_widget_lo": "Vert en dessous de %",
        "set_widget_hi": "Rouge au-dessus de %",
        "set_widget_hint": "Glissez pour déplacer · Ctrl+molette redimensionne"
                           " · Échap/× le masque",
        "set_refresh": "Intervalle d'actualisation",
        "set_lang": "Langue",
        "restart_note": "la langue s'applique au redémarrage",
        "idle_m": "inactif {m}m",
        "idle_h": "inactif {h}h",
        "id_hint": "id : {id}…  (2×clic = copier)",
        "copied": "copié ✓",
        "copied_term": "copié ✓ — collez dans le terminal",
        "stats_card": "STATISTIQUES",
        "today": "Aujourd'hui",
        "total": "Total",
        "replies": "réponses",
        "equiv": "~${c} équiv.",
        "sessions_w": "sessions",
        "tools_card": "OUTILS  (clic = copier la commande)",
        "tool_monitor": "Moniteur en direct dans le terminal",
        "tool_statusline": "Statusline dans Claude Code",
        "tool_ext": "Vue étendue (7 jours)",
        "installed": "installé ✓",
        "not_installed": "non installé",
        "configured": "configuré ✓",
        "not_configured": "non configuré",
        "node_ok": "Node ✓",
        "node_missing": "Node.js manquant",
        "ccusage_loading": "exécution de ccusage… (1re fois ~1 min)",
        "ccusage_nodata": "aucune donnée",
        "updated": "mis à jour {t} · historique depuis {d}",
        "next_in": "⟳ {s}s",
        "no_data": "Aucune donnée",
        "run_once": "lancez Claude Code au moins une fois",
        "empty_dir": "vide / introuvable",
        "error": "erreur",
        "err_no_creds": "aucune identification (lancez /login dans Claude Code)",
        "err_token": "jeton expiré — ouvrez Claude Code une fois",
        "err_rate": "API limitée, nouvel essai",
        "err_offline": "hors ligne ({e})",
        "err_npx": "npx manquant — installez Node.js (nodejs.org)",
        "err_timeout": "délai dépassé — le 1er lancement télécharge le paquet,"
                       " réessayez",
        "day_suffix": "j",
        "dow": "lun mar mer jeu ven sam dim",
        "sect_notif": "Notifications",
        "fable_zero": "Utilisation Fable : 0%",
        "fable_local": "Fable ≈{p}% des tokens · {t}",
        "donate": "☕ Offre-moi un café",
        "set_autostart": "Lancer avec Windows",
        "set_grid": "Grille de terminaux",
        "set_grid_monitor": "Écran",
        "grid_mon_same": "écran du widget",
        "set_grid_cols": "Colonnes",
        "grid_auto": "0 = auto",
        "set_grid_gap": "Espace px",
        "set_grid_hint": "▦ / F7 / menu de la barre : range tous les terminaux"
                         " Claude Code en grille sur cet écran. Les onglets"
                         " d'une même fenêtre Windows Terminal comptent pour"
                         " une seule fenêtre.",
        "grid_title": "GRILLE DE TERMINAUX",
        "grid_done": "{n} terminaux · grille {c}×{r} · écran {m}",
        "grid_partial": "{ok}/{n} placés · échecs : {t}",
        "grid_none": "aucun terminal Claude Code trouvé",
        "si_title": "ÉTAT DE LA SESSION",
        "si_version": "Claude Code",
        "si_id": "ID de session",
        "si_cwd": "Répertoire",
        "si_branch": "Branche git",
        "si_model": "Modèle",
        "si_perm": "Permissions",
        "si_login": "Compte",
        "si_time": "Début / dernière",
        "si_activity": "Activité",
        "si_status": "État",
        "si_prompt": "Dernier prompt",
        "si_hint": "clic = copier l'ID · clic droit = ouvrir le dossier · clic-milieu = terminal (agrandi) · survol = ce panneau · F3 = noms ⇄ dossiers",
        "label_titles": "noms des sessions",
        "label_folders": "dossiers des projets",
        "label_mode": "étiquettes : {m}",
        "folder_missing": "dossier introuvable",
        "st_shell": "shell",
        "dot_status": "couleurs d'état",
        "dot_identity": "couleurs des sessions (/color)",
        "dot_mode": "points : {m}",
        "si_name": "Nom de session",
        "si_color": "Couleur",
        "si_bridge": "Session distante",
        "si_memory": "Fichiers mémoire",
        "si_mcp": "Serveurs MCP",
        "si_settings": "Paramètres",
        "si_terminal": "Terminal",
        "si_none": "aucun",
        "si_lines": "lignes",
        "si_limits": "Limites de débit",
        "si_cache": "Cache de prompt",
        "si_hit": "hit",
        "si_recached": "remis en cache",
        "si_managed": "managé",
        "grid_nomon": "écran {m} introuvable ({n} connectés)",
        "grid_busy": "grille déjà en cours",
        "set_glide": "Vol",
        "glide_off": "instantané",
        "glide_line": "ligne",
        "glide_arc": "arc (ninja)",
        "set_fx": "Animation overlay pendant l'alignement",
        "rename_done": "{n} terminaux → dossier du projet",
        "set_hotkey": "Raccourci global",
        "hotkey_hint": "ex. ctrl+alt+g · vide = off",
        "hotkey_ok": "actif ✓",
        "hotkey_bad": "invalide ou déjà pris",
        "closed_card": "FERMÉES RÉCEMMENT · {n}",
        "toggle_closed": "🖱 - ⇄ - fermées : {n}",
        "si_context": "Contexte",
        "ctx_left": "~{p}% libre",
        "hotkey_off": "off",
        "tray_grid": "Grille des terminaux",
        "tray_grid_mon": "Grille → écran {m}",
    },
    "de": {
        "acct_card": "KONTO  (aus ~/.claude.json gelesen)",
        "not_logged": "nicht angemeldet",
        "run_login": "/login in Claude Code ausführen",
        "personal": "persönliches Konto",
        "block_card": "5-STUNDEN-FENSTER",
        "official_tag": "OFFIZIELL ANTHROPIC ✓",
        "official_cached": "OFFIZIELL ANTHROPIC ✓ · letzter Wert",
        "local_tag": "lokale Schätzung ({err})",
        "idle": "Inaktiv",
        "first_req": "die erste Anfrage startet ein neues Fenster",
        "left": "noch {t}",
        "reset": "Reset {t}",
        "week_card": "7-TAGE-FENSTER",
        "week_local": "letzte 7 Tage (lokal)",
        "sess_card": "AKTIVE SITZUNGEN (TERMINAL) · {n}",
        "idle_card": "INAKTIVE SITZUNGEN · {n}",
        "toggle_idle": "🖱 - ⇄ - inaktiv: {n}",
        "toggle_active": "🖱 - ⇄ - aktiv: {n}",
        "no_sessions": "keine",
        "st_thinking": "denkt…",
        "st_needs": "wartet auf dich!",
        "st_answered": "geantwortet ✓",
        "st_standby": "Standby",
        "st_closed": "geschlossen",
        "closed_m": "geschlossen · {m}m",
        "closed_h": "geschlossen · {h}h",
        "toast_answered": "Antwort bereit",
        "toast_needs": "wartet auf deine Bestätigung",
        "toast_usage": "{p}% des 5-Stunden-Fensters genutzt",
        "term_notfound": "Terminal nicht gefunden",
        "tray_show": "Widget anzeigen",
        "tray_exit": "Beenden",
        "settings_title": "EINSTELLUNGEN",
        "set_opacity": "Deckkraft",
        "set_ontop": "Immer im Vordergrund",
        "set_taskbar": "In Taskleiste anzeigen",
        "set_notif": "Toast-Benachrichtigungen",
        "set_sound": "Benachrichtigungston",
        "set_usage": "Nutzungsalarme (alle 5% / 1% über 90%)",
        "set_endwarn": "Fensterende-Warnungen (30/15/5 Min)",
        "toast_endwarn": "5h-Fenster endet in {m} Min · {p}% genutzt",
        "set_status": "Claude-Statusanzeige (status.claude.com)",
        "stat_operational": "betriebsbereit",
        "stat_degraded": "beeinträchtigt",
        "stat_partial": "Teilausfall",
        "stat_major": "schwerer Ausfall",
        "stat_maint": "Wartung",
        "stat_unknown": "Status unbekannt",
        "theme_changed": "Thema: {name}",
        "set_widget": "Desktop-Mini-Widget",
        "set_widget_show": "Mini-Widget anzeigen",
        "set_widget_lo": "Grün unter %",
        "set_widget_hi": "Rot über %",
        "set_widget_hint": "Ziehen zum Verschieben · Strg+Rad ändert Größe"
                           " · Esc/× blendet aus",
        "set_refresh": "Aktualisierungsintervall",
        "set_lang": "Sprache",
        "restart_note": "Sprache gilt nach Neustart",
        "idle_m": "inaktiv {m}m",
        "idle_h": "inaktiv {h}h",
        "id_hint": "id: {id}…  (2×Klick = kopieren)",
        "copied": "kopiert ✓",
        "copied_term": "kopiert ✓ — im Terminal einfügen",
        "stats_card": "STATISTIK",
        "today": "Heute",
        "total": "Gesamt",
        "replies": "Antworten",
        "equiv": "~${c} entspr.",
        "sessions_w": "Sitzungen",
        "tools_card": "TOOLS  (Klick = Befehl kopieren)",
        "tool_monitor": "Live-Monitor im Terminal",
        "tool_statusline": "Statusline in Claude Code",
        "tool_ext": "Erweiterte Ansicht (7 Tage)",
        "installed": "installiert ✓",
        "not_installed": "nicht installiert",
        "configured": "konfiguriert ✓",
        "not_configured": "nicht konfiguriert",
        "node_ok": "Node ✓",
        "node_missing": "Node.js fehlt",
        "ccusage_loading": "ccusage läuft… (erster Lauf ~1 Min)",
        "ccusage_nodata": "keine Daten",
        "updated": "aktualisiert {t} · Verlauf seit {d}",
        "next_in": "⟳ {s}s",
        "no_data": "Keine Daten",
        "run_once": "Claude Code mindestens einmal ausführen",
        "empty_dir": "leer / fehlt",
        "error": "Fehler",
        "err_no_creds": "keine Anmeldedaten (/login in Claude Code)",
        "err_token": "Token abgelaufen — Claude Code einmal öffnen",
        "err_rate": "API gedrosselt, erneuter Versuch",
        "err_offline": "offline ({e})",
        "err_npx": "npx fehlt — Node.js installieren (nodejs.org)",
        "err_timeout": "Zeitüberschreitung — erster Lauf lädt das Paket,"
                       " erneut versuchen",
        "day_suffix": "T",
        "dow": "Mo Di Mi Do Fr Sa So",
        "sect_notif": "Benachrichtigungen",
        "fable_zero": "Fable-Nutzung: 0%",
        "fable_local": "Fable ≈{p}% der Tokens · {t}",
        "donate": "☕ Spendier mir einen Kaffee",
        "set_autostart": "Mit Windows starten",
        "set_grid": "Terminal-Raster",
        "set_grid_monitor": "Monitor",
        "grid_mon_same": "Monitor des Widgets",
        "set_grid_cols": "Spalten",
        "grid_auto": "0 = auto",
        "set_grid_gap": "Abstand px",
        "set_grid_hint": "▦ / F7 / Tray-Menü: ordnet alle Claude-Code-Terminals"
                         " als Raster auf diesem Monitor an. Tabs in einem"
                         " Windows-Terminal-Fenster zählen als ein Fenster.",
        "grid_title": "TERMINAL-RASTER",
        "grid_done": "{n} Terminals · Raster {c}×{r} · Monitor {m}",
        "grid_partial": "{ok}/{n} platziert · fehlgeschlagen: {t}",
        "grid_none": "keine Claude-Code-Terminals gefunden",
        "si_title": "SITZUNGSSTATUS",
        "si_version": "Claude Code",
        "si_id": "Sitzungs-ID",
        "si_cwd": "Verzeichnis",
        "si_branch": "Git-Branch",
        "si_model": "Modell",
        "si_perm": "Berechtigungen",
        "si_login": "Konto",
        "si_time": "Start / zuletzt",
        "si_activity": "Aktivität",
        "si_status": "Status",
        "si_prompt": "Letzter Prompt",
        "si_hint": "Klick = ID kopieren · Rechtsklick = Ordner öffnen · Mittelklick = Terminal (maximiert) · Hover = dieses Panel · F3 = Namen ⇄ Ordner",
        "label_titles": "Sitzungsnamen",
        "label_folders": "Projektordner",
        "label_mode": "Beschriftung: {m}",
        "folder_missing": "Ordner nicht gefunden",
        "st_shell": "Shell",
        "dot_status": "Statusfarben",
        "dot_identity": "Sitzungsfarben (/color)",
        "dot_mode": "Punkte: {m}",
        "si_name": "Sitzungsname",
        "si_color": "Farbe",
        "si_bridge": "Remote-Sitzung",
        "si_memory": "Memory-Dateien",
        "si_mcp": "MCP-Server",
        "si_settings": "Einstellungen",
        "si_terminal": "Terminal",
        "si_none": "keine",
        "si_lines": "Zeilen",
        "si_limits": "Rate-Limits",
        "si_cache": "Prompt-Cache",
        "si_hit": "Treffer",
        "si_recached": "neu gecacht",
        "si_managed": "verwaltet",
        "grid_nomon": "Monitor {m} nicht gefunden ({n} angeschlossen)",
        "grid_busy": "Raster läuft bereits",
        "set_glide": "Flug",
        "glide_off": "sofort",
        "glide_line": "gerade",
        "glide_arc": "Bogen (Ninja)",
        "set_fx": "Overlay-Show beim Anordnen",
        "rename_done": "{n} Terminals → Projektordner",
        "set_hotkey": "Globaler Hotkey",
        "hotkey_hint": "z. B. ctrl+alt+g · leer = aus",
        "hotkey_ok": "aktiv ✓",
        "hotkey_bad": "ungültig oder schon belegt",
        "closed_card": "KÜRZLICH GESCHLOSSEN · {n}",
        "toggle_closed": "🖱 - ⇄ - geschlossen: {n}",
        "si_context": "Kontext",
        "ctx_left": "~{p}% frei",
        "hotkey_off": "aus",
        "tray_grid": "Terminals anordnen",
        "tray_grid_mon": "Raster → Monitor {m}",
    },
    "it": {
        "acct_card": "ACCOUNT  (letto da ~/.claude.json)",
        "not_logged": "non connesso",
        "run_login": "esegui /login in Claude Code",
        "personal": "account personale",
        "block_card": "FINESTRA DI 5 ORE",
        "official_tag": "UFFICIALE ANTHROPIC ✓",
        "official_cached": "UFFICIALE ANTHROPIC ✓ · ultimo valore",
        "local_tag": "stima locale ({err})",
        "idle": "Inattivo",
        "first_req": "la prima richiesta apre una nuova finestra",
        "left": "{t} rimasti",
        "reset": "reset {t}",
        "week_card": "FINESTRA DI 7 GIORNI",
        "week_local": "ultimi 7 giorni (locale)",
        "sess_card": "SESSIONI ATTIVE (TERMINALE) · {n}",
        "idle_card": "SESSIONI INATTIVE · {n}",
        "toggle_idle": "🖱 - ⇄ - inattive: {n}",
        "toggle_active": "🖱 - ⇄ - attive: {n}",
        "no_sessions": "nessuna",
        "st_thinking": "sta pensando…",
        "st_needs": "richiede te!",
        "st_answered": "risposto ✓",
        "st_standby": "in attesa",
        "st_closed": "chiuso",
        "closed_m": "chiuso · {m}m",
        "closed_h": "chiuso · {h}h",
        "toast_answered": "risposta pronta",
        "toast_needs": "in attesa della tua conferma",
        "toast_usage": "{p}% della finestra di 5 ore usato",
        "term_notfound": "terminale non trovato",
        "tray_show": "Mostra widget",
        "tray_exit": "Esci",
        "settings_title": "IMPOSTAZIONI",
        "set_opacity": "Opacità",
        "set_ontop": "Sempre in primo piano",
        "set_taskbar": "Mostra nella barra delle applicazioni",
        "set_notif": "Notifiche toast",
        "set_sound": "Suono notifiche",
        "set_usage": "Avvisi di utilizzo (ogni 5% / 1% oltre 90%)",
        "set_endwarn": "Avvisi di fine finestra (30/15/5 min)",
        "toast_endwarn": "finestra 5h finisce tra {m} min · {p}% usato",
        "set_status": "Indicatore stato Claude (status.claude.com)",
        "stat_operational": "operativo",
        "stat_degraded": "degradato",
        "stat_partial": "guasto parziale",
        "stat_major": "guasto grave",
        "stat_maint": "manutenzione",
        "stat_unknown": "stato sconosciuto",
        "theme_changed": "tema: {name}",
        "set_widget": "Mini-widget desktop",
        "set_widget_show": "Mostra mini-widget",
        "set_widget_lo": "Verde sotto %",
        "set_widget_hi": "Rosso sopra %",
        "set_widget_hint": "Trascina per spostare · Ctrl+rotella ridimensiona"
                           " · Esc/× lo nasconde",
        "set_refresh": "Intervallo aggiornamento",
        "set_lang": "Lingua",
        "restart_note": "la lingua si applica al riavvio",
        "idle_m": "inattivo {m}m",
        "idle_h": "inattivo {h}h",
        "id_hint": "id: {id}…  (2×clic = copia)",
        "copied": "copiato ✓",
        "copied_term": "copiato ✓ — incolla nel terminale",
        "stats_card": "STATISTICHE",
        "today": "Oggi",
        "total": "Totale",
        "replies": "risposte",
        "equiv": "~${c} equiv.",
        "sessions_w": "sessioni",
        "tools_card": "STRUMENTI  (clic = copia comando)",
        "tool_monitor": "Monitor live nel terminale",
        "tool_statusline": "Statusline in Claude Code",
        "tool_ext": "Vista estesa (7 giorni)",
        "installed": "installato ✓",
        "not_installed": "non installato",
        "configured": "configurato ✓",
        "not_configured": "non configurato",
        "node_ok": "Node ✓",
        "node_missing": "Node.js mancante",
        "ccusage_loading": "esecuzione ccusage… (prima volta ~1 min)",
        "ccusage_nodata": "nessun dato",
        "updated": "aggiornato {t} · cronologia dal {d}",
        "next_in": "⟳ {s}s",
        "no_data": "Nessun dato",
        "run_once": "esegui Claude Code almeno una volta",
        "empty_dir": "vuoto / mancante",
        "error": "errore",
        "err_no_creds": "nessuna credenziale (esegui /login in Claude Code)",
        "err_token": "token scaduto — apri Claude Code una volta",
        "err_rate": "API limitata, riprovo",
        "err_offline": "offline ({e})",
        "err_npx": "npx mancante — installa Node.js (nodejs.org)",
        "err_timeout": "timeout — il primo avvio scarica il pacchetto, riprova",
        "day_suffix": "g",
        "dow": "lun mar mer gio ven sab dom",
        "sect_notif": "Notifiche",
        "fable_zero": "Utilizzo Fable: 0%",
        "fable_local": "Fable ≈{p}% dei token · {t}",
        "donate": "☕ Offrimi un caffè",
        "set_autostart": "Avvia con Windows",
        "set_grid": "Griglia terminali",
        "set_grid_monitor": "Monitor",
        "grid_mon_same": "monitor del widget",
        "set_grid_cols": "Colonne",
        "grid_auto": "0 = auto",
        "set_grid_gap": "Spazio px",
        "set_grid_hint": "▦ / F7 / menu tray: dispone tutti i terminali Claude"
                         " Code in una griglia su quel monitor. Le schede di"
                         " una stessa finestra Windows Terminal contano come"
                         " una sola finestra.",
        "grid_title": "GRIGLIA TERMINALI",
        "grid_done": "{n} terminali · griglia {c}×{r} · monitor {m}",
        "grid_partial": "{ok}/{n} posizionati · falliti: {t}",
        "grid_none": "nessun terminale Claude Code trovato",
        "si_title": "STATO SESSIONE",
        "si_version": "Claude Code",
        "si_id": "ID sessione",
        "si_cwd": "Directory",
        "si_branch": "Branch git",
        "si_model": "Modello",
        "si_perm": "Permessi",
        "si_login": "Account",
        "si_time": "Inizio / ultima",
        "si_activity": "Attività",
        "si_status": "Stato",
        "si_prompt": "Ultimo prompt",
        "si_hint": "clic = copia ID · clic destro = apri cartella · clic centrale = terminale (massimizzato) · hover = questo pannello · F3 = nomi ⇄ cartelle",
        "label_titles": "nomi sessioni",
        "label_folders": "cartelle progetto",
        "label_mode": "etichette: {m}",
        "folder_missing": "cartella non trovata",
        "st_shell": "shell",
        "dot_status": "colori di stato",
        "dot_identity": "colori delle sessioni (/color)",
        "dot_mode": "punti: {m}",
        "si_name": "Nome sessione",
        "si_color": "Colore",
        "si_bridge": "Sessione remota",
        "si_memory": "File memoria",
        "si_mcp": "Server MCP",
        "si_settings": "Impostazioni",
        "si_terminal": "Terminale",
        "si_none": "nessuno",
        "si_lines": "righe",
        "si_limits": "Limiti di rate",
        "si_cache": "Cache prompt",
        "si_hit": "hit",
        "si_recached": "ri-cachati",
        "si_managed": "gestito",
        "grid_nomon": "monitor {m} non trovato ({n} collegati)",
        "grid_busy": "griglia già in corso",
        "set_glide": "Volo",
        "glide_off": "istantaneo",
        "glide_line": "retta",
        "glide_arc": "arco (ninja)",
        "set_fx": "Show overlay durante l'allineamento",
        "rename_done": "{n} terminali → cartella del progetto",
        "set_hotkey": "Scorciatoia globale",
        "hotkey_hint": "es. ctrl+alt+g · vuoto = off",
        "hotkey_ok": "attiva ✓",
        "hotkey_bad": "non valida o già in uso",
        "closed_card": "CHIUSE DI RECENTE · {n}",
        "toggle_closed": "🖱 - ⇄ - chiuse: {n}",
        "si_context": "Contesto",
        "ctx_left": "~{p}% libero",
        "hotkey_off": "off",
        "tray_grid": "Griglia terminali",
        "tray_grid_mon": "Griglia → monitor {m}",
    },
    "es": {
        "acct_card": "CUENTA  (leído de ~/.claude.json)",
        "not_logged": "no conectado",
        "run_login": "ejecuta /login en Claude Code",
        "personal": "cuenta personal",
        "block_card": "VENTANA DE 5 HORAS",
        "official_tag": "OFICIAL ANTHROPIC ✓",
        "official_cached": "OFICIAL ANTHROPIC ✓ · último valor",
        "local_tag": "estimación local ({err})",
        "idle": "Inactivo",
        "first_req": "la primera petición abre una nueva ventana",
        "left": "quedan {t}",
        "reset": "reinicio {t}",
        "week_card": "VENTANA DE 7 DÍAS",
        "week_local": "últimos 7 días (local)",
        "sess_card": "SESIONES ACTIVAS (TERMINAL) · {n}",
        "idle_card": "SESIONES INACTIVAS · {n}",
        "toggle_idle": "🖱 - ⇄ - inactivas: {n}",
        "toggle_active": "🖱 - ⇄ - activas: {n}",
        "no_sessions": "ninguna",
        "st_thinking": "pensando…",
        "st_needs": "¡te necesita!",
        "st_answered": "respondió ✓",
        "st_standby": "en espera",
        "st_closed": "cerrado",
        "closed_m": "cerrado · {m}m",
        "closed_h": "cerrado · {h}h",
        "toast_answered": "respuesta lista",
        "toast_needs": "esperando tu aprobación",
        "toast_usage": "{p}% de la ventana de 5 horas usado",
        "term_notfound": "terminal no encontrado",
        "tray_show": "Mostrar widget",
        "tray_exit": "Salir",
        "settings_title": "AJUSTES",
        "set_opacity": "Opacidad",
        "set_ontop": "Siempre visible",
        "set_taskbar": "Mostrar en la barra de tareas",
        "set_notif": "Notificaciones toast",
        "set_sound": "Sonido de notificación",
        "set_usage": "Alertas de uso (cada 5% / 1% tras 90%)",
        "set_endwarn": "Avisos de fin de ventana (30/15/5 min)",
        "toast_endwarn": "la ventana de 5h termina en {m} min · {p}% usado",
        "set_status": "Indicador de estado de Claude (status.claude.com)",
        "stat_operational": "operativo",
        "stat_degraded": "degradado",
        "stat_partial": "interrupción parcial",
        "stat_major": "interrupción grave",
        "stat_maint": "mantenimiento",
        "stat_unknown": "estado desconocido",
        "theme_changed": "tema: {name}",
        "set_widget": "Mini-widget de escritorio",
        "set_widget_show": "Mostrar mini-widget",
        "set_widget_lo": "Verde por debajo de %",
        "set_widget_hi": "Rojo por encima de %",
        "set_widget_hint": "Arrastra para mover · Ctrl+rueda redimensiona"
                           " · Esc/× lo oculta",
        "set_refresh": "Intervalo de actualización",
        "set_lang": "Idioma",
        "restart_note": "el idioma se aplica al reiniciar",
        "idle_m": "inactivo {m}m",
        "idle_h": "inactivo {h}h",
        "id_hint": "id: {id}…  (2×clic = copiar)",
        "copied": "copiado ✓",
        "copied_term": "copiado ✓ — pega en el terminal",
        "stats_card": "ESTADÍSTICAS",
        "today": "Hoy",
        "total": "Total",
        "replies": "respuestas",
        "equiv": "~${c} equiv.",
        "sessions_w": "sesiones",
        "tools_card": "HERRAMIENTAS  (clic = copiar comando)",
        "tool_monitor": "Monitor en vivo en el terminal",
        "tool_statusline": "Statusline en Claude Code",
        "tool_ext": "Vista ampliada (7 días)",
        "installed": "instalado ✓",
        "not_installed": "no instalado",
        "configured": "configurado ✓",
        "not_configured": "no configurado",
        "node_ok": "Node ✓",
        "node_missing": "falta Node.js",
        "ccusage_loading": "ejecutando ccusage… (primera vez ~1 min)",
        "ccusage_nodata": "sin datos",
        "updated": "actualizado {t} · historial desde {d}",
        "next_in": "⟳ {s}s",
        "no_data": "Sin datos",
        "run_once": "ejecuta Claude Code al menos una vez",
        "empty_dir": "vacío / inexistente",
        "error": "error",
        "err_no_creds": "sin credenciales (ejecuta /login en Claude Code)",
        "err_token": "token caducado — abre Claude Code una vez",
        "err_rate": "API limitada, reintentando",
        "err_offline": "sin conexión ({e})",
        "err_npx": "falta npx — instala Node.js (nodejs.org)",
        "err_timeout": "tiempo agotado — el primer arranque descarga el paquete,"
                       " reintenta",
        "day_suffix": "d",
        "dow": "lun mar mié jue vie sáb dom",
        "sect_notif": "Notificaciones",
        "fable_zero": "Uso de Fable: 0%",
        "fable_local": "Fable ≈{p}% de tokens · {t}",
        "donate": "☕ Invítame un café",
        "set_autostart": "Iniciar con Windows",
        "set_grid": "Cuadrícula de terminales",
        "set_grid_monitor": "Monitor",
        "grid_mon_same": "monitor del widget",
        "set_grid_cols": "Columnas",
        "grid_auto": "0 = auto",
        "set_grid_gap": "Espacio px",
        "set_grid_hint": "▦ / F7 / menú de la bandeja: coloca todos los"
                         " terminales de Claude Code en una cuadrícula en ese"
                         " monitor. Las pestañas de una misma ventana de Windows"
                         " Terminal cuentan como una sola ventana.",
        "grid_title": "CUADRÍCULA DE TERMINALES",
        "grid_done": "{n} terminales · cuadrícula {c}×{r} · monitor {m}",
        "grid_partial": "{ok}/{n} colocados · fallidos: {t}",
        "grid_none": "no se encontraron terminales de Claude Code",
        "si_title": "ESTADO DE LA SESIÓN",
        "si_version": "Claude Code",
        "si_id": "ID de sesión",
        "si_cwd": "Directorio",
        "si_branch": "Rama git",
        "si_model": "Modelo",
        "si_perm": "Permisos",
        "si_login": "Cuenta",
        "si_time": "Inicio / última",
        "si_activity": "Actividad",
        "si_status": "Estado",
        "si_prompt": "Último prompt",
        "si_hint": "clic = copiar ID · clic derecho = abrir carpeta · clic central = terminal (maximizado) · hover = este panel · F3 = nombres ⇄ carpetas",
        "label_titles": "nombres de sesión",
        "label_folders": "carpetas de proyecto",
        "label_mode": "etiquetas: {m}",
        "folder_missing": "carpeta no encontrada",
        "st_shell": "shell",
        "dot_status": "colores de estado",
        "dot_identity": "colores de sesión (/color)",
        "dot_mode": "puntos: {m}",
        "si_name": "Nombre de sesión",
        "si_color": "Color",
        "si_bridge": "Sesión remota",
        "si_memory": "Archivos de memoria",
        "si_mcp": "Servidores MCP",
        "si_settings": "Ajustes",
        "si_terminal": "Terminal",
        "si_none": "ninguno",
        "si_lines": "líneas",
        "si_limits": "Límites de uso",
        "si_cache": "Caché de prompt",
        "si_hit": "aciertos",
        "si_recached": "re-cacheados",
        "si_managed": "gestionado",
        "grid_nomon": "monitor {m} no encontrado ({n} conectados)",
        "grid_busy": "la cuadrícula ya se está ejecutando",
        "set_glide": "Vuelo",
        "glide_off": "instantáneo",
        "glide_line": "recta",
        "glide_arc": "arco (ninja)",
        "set_fx": "Show overlay al alinear",
        "rename_done": "{n} terminales → carpeta del proyecto",
        "set_hotkey": "Atajo global",
        "hotkey_hint": "ej. ctrl+alt+g · vacío = off",
        "hotkey_ok": "activo ✓",
        "hotkey_bad": "inválido o ya en uso",
        "closed_card": "CERRADAS RECIENTEMENTE · {n}",
        "toggle_closed": "🖱 - ⇄ - cerradas: {n}",
        "si_context": "Contexto",
        "ctx_left": "~{p}% libre",
        "hotkey_off": "off",
        "tray_grid": "Cuadrícula de terminales",
        "tray_grid_mon": "Cuadrícula → monitor {m}",
    },
}

LANG = "en"


def tr(key, **kw):
    table = LANGS.get(LANG) or LANGS["en"]
    s = table.get(key) or LANGS["en"].get(key, key)
    return s.format(**kw) if kw else s


def _sanitize_config(cfg):
    """Coerce/clamp every value so a hand-edited or corrupted config can
    never crash the app (e.g. "x": null, "widget_hi" <= "widget_lo")."""
    def num(key, lo, hi, cast=int, allow_none=False):
        v = cfg.get(key)
        if v is None and allow_none:
            return
        try:
            cfg[key] = max(lo, min(hi, cast(v)))
        except (TypeError, ValueError):
            cfg[key] = DEFAULT_CONFIG[key]
    num("x", -20000, 20000)
    num("y", -20000, 20000)
    num("widget_x", -20000, 20000, allow_none=True)
    num("widget_y", -20000, 20000, allow_none=True)
    num("opacity", 0.5, 1.0, cast=float)
    num("widget_scale", 0.7, 1.4, cast=float)
    num("theme", 0, len(THEMES) - 1)
    num("widget_lo", 0, 99)
    num("widget_hi", 1, 100)
    num("grid_monitor", 0, 16)
    num("grid_cols", 0, 8)
    num("grid_gap", 0, 64)
    if cfg["widget_hi"] <= cfg["widget_lo"]:
        cfg["widget_hi"] = min(100, cfg["widget_lo"] + 1)
    try:
        cfg["refresh_seconds"] = int(cfg.get("refresh_seconds"))
    except (TypeError, ValueError):
        cfg["refresh_seconds"] = DEFAULT_CONFIG["refresh_seconds"]
    if cfg["refresh_seconds"] not in (30, 60, 120, 180, 300):
        cfg["refresh_seconds"] = min((30, 60, 120, 180, 300),
                                     key=lambda s: abs(s - cfg["refresh_seconds"]))
    for key in ("always_on_top", "show_in_taskbar", "notifications",
                "notify_sound", "notify_usage", "notify_window_end",
                "status_indicator", "widget_shown", "widget_pinned"):
        cfg[key] = bool(cfg.get(key, DEFAULT_CONFIG[key]))
    if cfg.get("language") not in LANGS:
        cfg["language"] = "en"
    if cfg.get("session_label") not in ("title", "folder"):
        cfg["session_label"] = "title"
    for key in [k for k in cfg if k not in DEFAULT_CONFIG]:
        del cfg[key]            # keys from old versions never pile up
    if cfg.get("dot_mode") not in ("status", "identity"):
        cfg["dot_mode"] = "status"
    if cfg.get("grid_glide") not in ("off", "line", "arc"):
        cfg["grid_glide"] = "off"
    if cfg.get("gauge_view") not in ("5h", "fable", "7d"):
        cfg["gauge_view"] = "5h"
    if not isinstance(cfg.get("grid_hotkey"), str):
        cfg["grid_hotkey"] = ""
    cfg["grid_hotkey"] = cfg["grid_hotkey"].strip()[:40]
    cfg["grid_fx"] = bool(cfg.get("grid_fx", False))


def load_config():
    global LANG
    cfg = dict(DEFAULT_CONFIG)
    for path in (CONFIG_FILE, FALLBACK_CONFIG):
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
            break
        except Exception:
            continue
    _sanitize_config(cfg)
    LANG = cfg["language"]
    return cfg


def _atomic_json_write(path, payload):
    """Write via temp file + os.replace so a crash mid-write can never leave
    a truncated JSON behind (a torn config silently reset all settings)."""
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp, path)


def save_config(cfg):
    for path in (CONFIG_FILE, FALLBACK_CONFIG):
        try:
            _atomic_json_write(path, cfg)
            return
        except Exception:
            continue


# ----------------------------------------------------------------------
#  TOOL DETECTION — claude-monitor / ccstatusline / Node.js
# ----------------------------------------------------------------------

def detect_tools():
    monitor = shutil.which("claude-monitor") is not None
    node = (shutil.which("node") is not None) or (shutil.which("npx") is not None)
    statusline = False
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            s = json.load(f)
        statusline = bool(s.get("statusLine"))
    except Exception:
        pass
    return {"monitor": monitor, "node": node, "statusline": statusline}


# ----------------------------------------------------------------------
#  ACCOUNT — from ~/.claude.json (written by Claude Code on login)
# ----------------------------------------------------------------------

def read_account():
    try:
        with open(CLAUDE_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    acc = data.get("oauthAccount") or {}
    if not acc:
        return None
    return {
        "email": acc.get("emailAddress", "?"),
        "org": acc.get("organizationName") or "",
        "role": acc.get("organizationRole") or "",
        "uuid": acc.get("accountUuid", ""),
        "version": data.get("lastOnboardingVersion", "2.0.0"),
    }


# ----------------------------------------------------------------------
#  OFFICIAL — the endpoint behind Claude Code's /usage command
# ----------------------------------------------------------------------

_official_cache = {"ts": 0.0, "data": None, "error": ""}


def _load_state():
    for path in (STATE_FILE, FALLBACK_STATE):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f) or {}
        except Exception:
            continue
    return {}


def _save_state(**update):
    """Read-modify-write of the small state file. Each key is owned by one
    feature (five_hour: the API snapshot; session_colors: the identity
    colors), so none of them can clobber another. Worker thread only."""
    state = _load_state()
    state.update(update)
    for path in (STATE_FILE, FALLBACK_STATE):
        try:
            _atomic_json_write(path, state)
            return
        except Exception:
            continue


def save_official_snapshot(pct, resets_at):
    """Remember the last known 5-hour window (percentage + reset time) so the
    card can keep counting down even when no terminal is active and the API no
    longer reports a live window."""
    if resets_at is None:
        return
    _save_state(five_hour={"pct": pct, "resets_at": resets_at.isoformat()})


def load_official_snapshot():
    """Return {"pct", "resets_at" (UTC datetime)} from the last saved window,
    or None if nothing was remembered yet / the file is unreadable."""
    try:
        fh = _load_state().get("five_hour") or {}
        resets_at = _parse_ts(fh.get("resets_at"))
        if fh.get("pct") is not None and resets_at:
            return {"pct": float(fh["pct"]), "resets_at": resets_at}
    except Exception:
        pass
    return None


def _read_oauth_token():
    try:
        with open(CREDENTIALS_FILE, "r", encoding="utf-8") as f:
            creds = json.load(f)
        oauth = creds.get("claudeAiOauth") or creds
        return oauth.get("accessToken")
    except Exception:
        return None


def fetch_official_usage(version="2.0.0", force=False):
    now = time.time()
    if not force and now - _official_cache["ts"] < OFFICIAL_REFRESH:
        return _official_cache["data"], _official_cache["error"]

    token = _read_oauth_token()
    if not token:
        _official_cache.update(ts=now, data=None, error=tr("err_no_creds"))
        return None, _official_cache["error"]

    req = urllib.request.Request(
        "https://api.anthropic.com/api/oauth/usage",
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": f"claude-code/{version}",
            "Content-Type": "application/json",
        })
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            raw = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as ex:
        msg = {401: tr("err_token"), 429: tr("err_rate")}.get(ex.code, f"HTTP {ex.code}")
        _official_cache.update(ts=now, data=None, error=msg)
        return None, msg
    except Exception as ex:
        _official_cache.update(ts=now, data=None,
                               error=tr("err_offline", e=type(ex).__name__))
        return None, _official_cache["error"]

    def period(key):
        p = raw.get(key)
        if not isinstance(p, dict) or p.get("utilization") is None:
            return None
        reset = p.get("resets_at")
        return {"pct": float(p["utilization"]),
                "resets_at": _parse_ts(reset) if reset else None}

    def find_period(*needles):
        """First period whose key name contains any needle. The API exposes
        per-model buckets under evolving (codename) keys, so match by
        substring instead of hardcoding — future-proof for e.g. a
        'seven_day_fable' key appearing once Anthropic ships it."""
        for k in raw:
            lk = str(k).lower()
            if any(n in lk for n in needles):
                p = period(k)
                if p:
                    return p
        return None

    def scoped_limit(*needles):
        """Per-model weekly buckets ALSO live in limits[] as weekly_scoped
        entries with scope.model.display_name (e.g. "Fable", percent 68) —
        this is the number claude.ai's usage page shows for the model."""
        for lim in (raw.get("limits") or []):
            if not isinstance(lim, dict) or lim.get("percent") is None:
                continue
            model = ((lim.get("scope") or {}).get("model") or {})
            label = " ".join(str(x).lower() for x in
                             (model.get("display_name"), model.get("id")))
            if any(n in label for n in needles):
                reset = lim.get("resets_at")
                return {"pct": float(lim["percent"]),
                        "resets_at": _parse_ts(reset) if reset else None}
        return None

    try:
        # an unexpected reply shape (error page, list, wrong types) must be
        # CACHED like any other failure: letting it raise skipped the cache
        # update, so every 30 s tick re-hit the endpoint instead of waiting
        # the 5-minute throttle — a self-inflicted 429
        if not isinstance(raw, dict):
            raise ValueError(f"unexpected reply ({type(raw).__name__})")
        data = {"five_hour": period("five_hour"),
                "seven_day": period("seven_day"),
                "seven_day_sonnet": (period("seven_day_sonnet")
                                     or scoped_limit("sonnet")),
                "seven_day_opus": (period("seven_day_opus")
                                   or scoped_limit("opus")),
                "fable": (find_period("fable", "mythos")
                          or scoped_limit("fable", "mythos"))}
    except Exception as ex:
        msg = f"{type(ex).__name__}: {ex}"[:60]
        _official_cache.update(ts=now, data=None, error=msg)
        return None, msg
    _official_cache.update(ts=now, data=data, error="")
    if data["five_hour"]:
        save_official_snapshot(data["five_hour"]["pct"],
                               data["five_hour"]["resets_at"])
    return data, ""


# ----------------------------------------------------------------------
#  ccusage — optional extended view (needs Node.js)
# ----------------------------------------------------------------------

_ccusage_cache = {"ts": 0.0, "rows": None, "error": ""}


def fetch_ccusage_daily(force=False):
    now = time.time()
    if (not force and _ccusage_cache["rows"] is not None
            and now - _ccusage_cache["ts"] < CCUSAGE_REFRESH):
        return _ccusage_cache["rows"], _ccusage_cache["error"]

    since = (datetime.now() - timedelta(days=6)).strftime("%Y%m%d")
    try:
        # absolute npx path (no shell, no CWD binary planting) + a PINNED
        # ccusage version: "@latest" would execute whatever was most recently
        # published to npm — a supply-chain hole. Bump deliberately.
        npx = shutil.which("npx.cmd") or shutil.which("npx")
        if not npx:
            raise RuntimeError(tr("err_npx"))
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        proc = subprocess.Popen(
            [npx, "-y", f"ccusage@{CCUSAGE_VERSION}", "daily", "--json",
             "--since", since],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            # explicit UTF-8: text=True alone decodes with the console code
            # page (cp1252), so any non-ASCII byte in ccusage's output
            # became a UnicodeDecodeError -> a bare "error" in the panel
            encoding="utf-8", errors="replace",
            creationflags=flags)
        try:
            stdout_s, stderr_s = proc.communicate(timeout=180)
        except subprocess.TimeoutExpired:
            # kill the WHOLE tree: killing only the npx wrapper would orphan
            # the node.exe child, which keeps running (and downloading)
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                               capture_output=True, creationflags=flags)
            else:
                proc.kill()
            raise
        out = subprocess.CompletedProcess(proc.args, proc.returncode,
                                          stdout_s, stderr_s)
        if out.returncode != 0:
            err = (out.stderr or out.stdout or "").strip()
            low = err.lower()
            if "not recognized" in low or "not found" in low:
                raise RuntimeError(tr("err_npx"))
            raise RuntimeError(err[-100:] or "ccusage failed")
        raw = out.stdout[out.stdout.find("{"):]
        data = json.loads(raw)
        rows = []
        for d in data.get("daily") or []:
            tok = d.get("totalTokens")
            if tok is None:
                tok = sum((d.get(k) or 0) for k in
                          ("inputTokens", "outputTokens",
                           "cacheCreationTokens", "cacheReadTokens"))
            rows.append({"date": str(d.get("period") or d.get("date") or "?"),
                         "tokens": int(tok or 0),
                         "cost": float(d.get("totalCost") or 0)})
        _ccusage_cache.update(ts=now, rows=rows, error="")
    except subprocess.TimeoutExpired:
        _ccusage_cache.update(ts=now, rows=None, error=tr("err_timeout"))
    except Exception as ex:
        _ccusage_cache.update(ts=now, rows=None, error=str(ex)[:100])
    return _ccusage_cache["rows"], _ccusage_cache["error"]


# ----------------------------------------------------------------------
#  STATUS — status.claude.com (Atlassian Statuspage public JSON API)
# ----------------------------------------------------------------------

_status_cache = {"ts": 0.0, "data": None, "error": ""}
_status_lock = threading.Lock()   # a forced fetch and the 60s poll can race

# Component state is the authoritative "is Claude Code up?" signal, so the dot
# color is driven by it. Incident impact is deliberately NOT used to raise the
# color: a "critical" incident can be a model-access/policy notice (e.g. the
# Mythos/Fable suspension) while every component stays operational — that is
# not a Claude Code outage and must read green.
_COMP_SEV = {"operational": 0, "under_maintenance": 1,
             "degraded_performance": 2, "partial_outage": 3, "major_outage": 4}
_SEV_COLOR = {0: "green", 1: "yellow", 2: "yellow", 3: "orange", 4: "red"}
_SEV_LABEL = {0: "stat_operational", 1: "stat_maint", 2: "stat_degraded",
              3: "stat_partial", 4: "stat_major"}
# overall page indicator (fallback if components can't be identified)
_INDICATOR_SEV = {"none": 0, "minor": 2, "major": 3, "critical": 4}


def _is_relevant_component(name):
    n = (name or "").lower()
    return "claude code" in n or "api.anthropic.com" in n or "claude api" in n


def fetch_claude_status(force=False):
    """Status of the 'Claude Code' and 'Claude API' components. The dot color
    is the worst of their component states; an incident name is surfaced only
    when one of those components is actually degraded (so model-access/policy
    banners with everything operational stay green). Returns (data, error);
    data = {"color","label","incident"} or None on failure."""
    with _status_lock:      # forced fetch vs 60s poll: serialize check+update
        return _fetch_claude_status_locked(force)


def _fetch_claude_status_locked(force):
    now = time.time()
    if not force and now - _status_cache["ts"] < STATUSPAGE_REFRESH:
        return _status_cache["data"], _status_cache["error"]
    try:
        req = urllib.request.Request(
            f"{STATUSPAGE_URL}/api/v2/summary.json",
            headers={"User-Agent": "ClaudeUsageWidget"})
        with urllib.request.urlopen(req, timeout=8) as r:
            raw = json.loads(r.read().decode("utf-8"))
    except Exception as ex:
        _status_cache.update(ts=now, data=None,
                             error=tr("err_offline", e=type(ex).__name__))
        return None, _status_cache["error"]

    relevant = [c for c in (raw.get("components") or [])
                if _is_relevant_component(c.get("name")) and not c.get("group")]
    rel_ids = {c.get("id") for c in relevant}

    if relevant:
        sev = max(_COMP_SEV.get(c.get("status"), 0) for c in relevant)
    else:                                   # page structure changed -> fallback
        ind = (raw.get("status") or {}).get("indicator", "none")
        sev = _INDICATOR_SEV.get(ind, 0)

    # only surface an incident when a relevant component is actually degraded;
    # a critical-impact banner with all components operational is ignored
    incident = None
    if sev > 0:
        for inc in (raw.get("incidents") or []):
            comp_ids = {c.get("id") for c in (inc.get("components") or [])}
            if (rel_ids and comp_ids & rel_ids) or not relevant:
                incident = inc.get("name")
                break

    data = {"color": _SEV_COLOR.get(sev, "green"),
            "label": tr(_SEV_LABEL.get(sev, "stat_operational")),
            "incident": incident}
    _status_cache.update(ts=now, data=data, error="")
    return data, ""


# ----------------------------------------------------------------------
#  LOCAL — parse the JSONL files written by Claude Code
# ----------------------------------------------------------------------

def _parse_ts(ts):
    try:
        if ts.endswith("Z"):
            ts = ts[:-1] + "+00:00"
        return datetime.fromisoformat(ts).astimezone(timezone.utc)
    except Exception:
        return None


TAIL_BYTES = 65536        # enough for the last few records of any session
TAIL_BIG = 262144         # session_info / cold ai-title lookup


def _read_tail(fp, size=TAIL_BYTES):
    """The last `size` bytes of a file as text, or None on I/O error. The
    ONE tail reader behind session_status, session_info and the cwd
    lookup (they used to carry three copies of the same open-seek-decode
    loop)."""
    try:
        total = os.path.getsize(fp)
        with open(fp, "rb") as f:
            f.seek(max(0, total - size))
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return None


def _records_newest_first(text):
    """Parsed JSON records of a transcript chunk, last line first. Blank
    lines, the torn first line of a tail and anything unparsable are
    skipped. Lazy, so callers that only need the last record pay for one
    json.loads."""
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            yield json.loads(line)
        except Exception:
            continue


def _model_family(model):
    m = (model or "").lower()
    if "fable" in m or "mythos" in m:
        return "fable"
    for fam in ("opus", "sonnet", "haiku"):
        if fam in m:
            return fam
    return "sonnet"


def _entry_cost(e):
    p = _price_cache.get(e["model"])
    if p is None:
        p = _price_cache[e["model"]] = _model_prices(e["model"])
    return (e["in"] * p["in"] + e["out"] * p["out"]
            + e["cache_w"] * p["cache_w"] + e["cache_r"] * p["cache_r"]) / 1_000_000


# Incremental transcript cache. Transcripts are append-only, so re-reading
# ALL of them on every refresh (O(total history bytes) forever — hundreds of
# MB after a few months) is pure waste: parse each file once, then only the
# bytes appended since the last tick. Keyed by absolute path.
#   {"size", "mtime", "offset", "entries" (parsed), "keys" (dedup set)}
_entries_cache = {}
_entries_seen = set()   # global (msg id, requestId) dedup, persists across scans


def _parse_usage_lines(text, project, mtime, fp, keys):
    out = []
    for line in text.splitlines():
        if '"usage"' not in line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        msg = d.get("message") or {}
        usage = msg.get("usage")
        if not usage:
            continue
        ts = _parse_ts(d.get("timestamp", ""))
        if ts is None:
            continue
        key = (msg.get("id"), d.get("requestId"))
        if key != (None, None):
            if key in _entries_seen:
                continue
            _entries_seen.add(key)
            keys.add(key)
        out.append({
            "ts": ts, "model": msg.get("model", ""),
            "in": usage.get("input_tokens", 0) or 0,
            "out": usage.get("output_tokens", 0) or 0,
            "cache_w": usage.get("cache_creation_input_tokens", 0) or 0,
            "cache_r": usage.get("cache_read_input_tokens", 0) or 0,
            "session": d.get("sessionId", Path(fp).stem),
            "project": project, "file_mtime": mtime,
            "file": fp,
        })
    return out


_CACHE_VER = 1
_cache_state = {"loaded": False, "dirty": False, "saved_at": 0.0}


def _load_entries_cache():
    """Warm _entries_cache/_entries_seen from disk so a fresh process (app
    start, the --grid / --stats CLI) skips re-parsing hundreds of MB of
    history. Every cached file is still verified against its current
    size/mtime by collect_entries, so a stale cache only costs a delta
    parse — and any load problem just falls back to the full parse."""
    _cache_state["loaded"] = True
    import pickle
    for path in (CACHE_FILE, FALLBACK_CACHE):
        try:
            with open(path, "rb") as f:
                blob = pickle.load(f)
            if blob.get("v") != _CACHE_VER:
                continue
            _entries_cache.update(blob["files"])
            _entries_seen.update(blob["seen"])
            return
        except Exception:
            continue


def save_entries_cache(force=False):
    """Persist the incremental parse cache (atomic replace, throttled to
    once per 5 minutes unless forced — e.g. on quit)."""
    if not _cache_state["dirty"]:
        return
    if not force and time.time() - _cache_state["saved_at"] < 300:
        return
    import pickle
    blob = {"v": _CACHE_VER, "files": _entries_cache, "seen": _entries_seen}
    for path in (CACHE_FILE, FALLBACK_CACHE):
        try:
            tmp = str(path) + ".tmp"
            with open(tmp, "wb") as f:
                pickle.dump(blob, f, protocol=4)
            os.replace(tmp, path)
            _cache_state.update(dirty=False, saved_at=time.time())
            return
        except Exception:
            continue


def collect_entries(_rescan=False):
    entries = []
    if not CLAUDE_DIR.exists():
        return entries
    if not _cache_state["loaded"]:
        _load_entries_cache()
    live, dirty = set(), False
    for fp in glob.glob(str(CLAUDE_DIR / "**" / "*.jsonl"), recursive=True):
        live.add(fp)
        project = Path(fp).parent.name
        try:
            st = os.stat(fp)
        except OSError:
            continue
        c = _entries_cache.get(fp)
        if c and c["size"] == st.st_size and c["mtime"] == st.st_mtime:
            entries.extend(c["entries"])        # unchanged: free
            continue
        if c and st.st_size > c["size"] and st.st_mtime >= c["mtime"]:
            start = c["offset"]                  # appended: parse the delta
        else:
            # rewritten/truncated (or mtime regressed — e.g. a cloud-sync
            # restore replacing the file): the global dedup bookkeeping may
            # now be wrong for OTHER files too, so flag a full rescan below
            if c:
                dirty = True
            c = {"entries": [], "offset": 0, "keys": set()}
            start = 0
        try:
            with open(fp, "rb") as f:
                f.seek(start)
                data = f.read()
        except OSError:
            continue
        cut = data.rfind(b"\n") + 1              # never parse a torn tail line
        text = data[:cut].decode("utf-8", errors="replace")
        # refresh file_mtime on the already-cached entries so session
        # activity detection (max file_mtime) keeps working after appends
        for e in c["entries"]:
            e["file_mtime"] = st.st_mtime
        c["entries"].extend(
            _parse_usage_lines(text, project, st.st_mtime, fp, c["keys"]))
        if cut:
            _cache_state["dirty"] = True
        c["offset"] = start + cut
        # store the CONSUMED size, not the stat size: a final line without a
        # trailing newline stays outside the fast path and is re-tried next
        # tick instead of being silently frozen out until the file grows
        c["size"], c["mtime"] = c["offset"], st.st_mtime
        _entries_cache[fp] = c
        entries.extend(c["entries"])
    for gone in [p for p in _entries_cache if p not in live]:
        # a deleted file may have OWNED dedup keys whose duplicates live in
        # other (unchanged, fast-pathed) files — those copies were never
        # cached, so removing keys alone would lose them forever
        dirty = True
        _cache_state["dirty"] = True
        del _entries_cache[gone]
    if dirty and not _rescan:
        _entries_cache.clear()
        _entries_seen.clear()
        return collect_entries(_rescan=True)    # rare; runs on the worker
    entries.sort(key=lambda e: e["ts"])
    return entries


def _filetime_to_epoch(ft):
    """Windows FILETIME (100 ns ticks since 1601) -> Unix seconds."""
    try:
        return (int(ft) - 116444736000000000) / 1e7
    except (TypeError, ValueError):
        return None


def read_session_registry():
    """Claude Code 2.1.x keeps a live registry of its open sessions in
    ~/.claude/sessions/<pid>.json: sessionId, pid, cwd, name, status ("busy"
    / "idle" / "shell"), version, updatedAt, ... — the authoritative answer
    to "is this terminal still open?" and "is Claude working?", no window
    title or transcript-tail guessing needed. Returns {sessionId: record}
    for entries whose process is really alive (pid exists AND its start
    time matches procStart, so a recycled pid can't impersonate a session);
    a session open in two terminals keeps the most recently updated record.
    Empty when the directory doesn't exist (older Claude Code) — callers
    then fall back to the heuristics."""
    out = {}
    if not SESSIONS_DIR.is_dir():
        return out
    try:
        import psutil
    except ImportError:
        psutil = None
    for fp in glob.glob(str(SESSIONS_DIR / "*.json")):
        try:
            with open(fp, "r", encoding="utf-8") as f:
                r = json.load(f) or {}
            pid, sid = int(r.get("pid") or 0), r.get("sessionId")
            if not pid or not sid:
                continue
            if psutil is not None:
                if not psutil.pid_exists(pid):
                    continue                            # stale file
                started = _filetime_to_epoch(r.get("procStart"))
                if started is not None:
                    try:
                        if abs(psutil.Process(pid).create_time() - started) > 5:
                            continue                    # pid recycled
                    except Exception:
                        continue
            prev = out.get(sid)
            if prev is None or (r.get("updatedAt") or 0) >= (prev.get("updatedAt") or 0):
                out[sid] = r
        except Exception:
            continue
    return out


def session_status(fp, live=None):
    """What a session's terminal is doing: "thinking" | "needs_you" |
    "answered" | "shell" (None on a transient I/O error).

    `live` is the session's registry status ("busy" / "idle" / "shell")
    when Claude Code's session registry has it: it decides thinking vs
    answered authoritatively (an interrupted or aborted turn no longer reads
    as "thinking" for 10 minutes), while the transcript heuristic below is
    still what detects "needs you" — a pending tool call is a permission
    prompt whichever way the registry words the wait.

    Heuristic on the transcript tail (also the whole story without a
    registry):
      - last record is a user prompt / tool result  -> Claude is generating
      - last record is assistant calling a tool and nothing followed for
        PENDING_TOOL_SECS -> almost always a permission prompt waiting for
        the user (rarely: a genuinely long-running tool)
      - last record is assistant text -> turn finished, answer delivered
    Sidechain (subagent) records are skipped: a subagent finishing its text
    does not mean the main agent's turn is over.
    """
    tail = _read_tail(fp)
    if tail is None:
        return None     # transient I/O error: caller keeps the LAST status
                        # (returning "answered" here fired false toasts)
    h = _status_heuristic(tail, fp)
    if h is None:
        return None
    if live == "shell":
        return "shell"
    if live == "busy":
        return "needs_you" if h == "needs_you" else "thinking"
    if live == "idle":
        return "needs_you" if h == "needs_you" else "answered"
    return h


def _status_heuristic(tail, fp):
    try:
        for d in _records_newest_first(tail):
            if d.get("type") not in ("user", "assistant") or d.get("isSidechain"):
                continue
            msg = d.get("message") or {}
            if d.get("type") == "user":
                return "thinking"
            content = msg.get("content")
            kinds = {c.get("type") for c in content
                     if isinstance(c, dict)} if isinstance(content, list) else set()
            if "tool_use" in kinds:
                ts = _parse_ts(d.get("timestamp", ""))
                age = ((datetime.now(timezone.utc) - ts).total_seconds()
                       if ts else time.time() - os.path.getmtime(fp))
                return "needs_you" if age > PENDING_TOOL_SECS else "thinking"
            if "text" in kinds:
                return "answered"
            return "thinking"   # thinking-only block: generation in progress
    except Exception:
        return None
    return "answered"


def session_info(fp):
    """What Claude Code's /status shows for a session, reconstructed from
    its transcript (the widget can't run /status inside that terminal):
    CLI version, working directory, git branch, model + effort (+ fast
    mode), permission mode, entry point, last prompt, AI title and the
    first / last timestamps. Reads a 64 KB head + 256 KB tail only, and
    stops as soon as every field is known, so it's cheap enough for the
    UI thread (a right-click). Main-agent records only."""
    out = {"version": None, "cwd": None, "branch": None, "model": None,
           "effort": None, "speed": None, "perm": None, "mode": None,
           "entry": None, "prompt": None, "title": None, "bridge": None,
           "started": None, "last": None,
           "color": _session_meta(fp)["color"]}
    try:
        with open(fp, "rb") as f:
            head = f.read(TAIL_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return out
    tail = _read_tail(fp, TAIL_BIG)
    if tail is None:
        return out
    for line in head.splitlines():
        try:
            ts = _parse_ts(json.loads(line).get("timestamp", ""))
        except Exception:
            continue
        if ts:
            out["started"] = ts
            break
    want = ("version", "cwd", "branch", "model", "perm", "mode", "prompt",
            "title", "entry")
    for d in _records_newest_first(tail):
        if out["last"] is None:
            out["last"] = _parse_ts(d.get("timestamp", ""))
        if d.get("isSidechain"):
            continue
        t = d.get("type")
        for src, dst in (("version", "version"), ("cwd", "cwd"),
                         ("gitBranch", "branch"), ("entrypoint", "entry"),
                         ("permissionMode", "perm")):
            if out[dst] is None and d.get(src):
                out[dst] = d[src]
        if out["mode"] is None and t == "mode" and d.get("mode"):
            out["mode"] = d["mode"]
        if out["prompt"] is None and t == "last-prompt" and d.get("lastPrompt"):
            # teammate / system messages arrive wrapped in XML-ish tags
            out["prompt"] = re.sub(r"<[^<>]{1,120}>", " ", d["lastPrompt"]).strip()
        if out["title"] is None and t == "ai-title" and d.get("aiTitle"):
            out["title"] = d["aiTitle"]
        if out["bridge"] is None and t == "bridge-session" and d.get("bridgeSessionId"):
            out["bridge"] = d["bridgeSessionId"]        # Remote Control / claude.ai link
        if out["model"] is None and t == "assistant":
            msg = d.get("message") or {}
            if msg.get("model"):
                out["model"] = msg["model"]
                out["effort"] = d.get("effort")
                out["speed"] = (msg.get("usage") or {}).get("speed")
        if all(out[k] is not None for k in want):
            break
    return out


_CTX_1M = ("fable", "mythos", "opus-4-6", "opus-4-7", "opus-4-8", "opus-5",
           "sonnet-4-6", "sonnet-5")


def _context_window(model):
    m = (model or "").lower()
    if "haiku" in m:
        return 200_000
    return 1_000_000 if any(k in m for k in _CTX_1M) else 200_000


_ctx_cache = {}


def context_left_pct(fp):
    """Cached by (size, mtime): the estimate only changes when the
    transcript does, so refreshes stop re-reading a 256 KB tail per row."""
    try:
        st = os.stat(fp)
    except OSError:
        return None
    c = _ctx_cache.get(fp)
    if c and c["size"] == st.st_size and c["mtime"] == st.st_mtime:
        return c["val"]
    val = _context_left_uncached(fp)
    if len(_ctx_cache) > 500:
        _ctx_cache.clear()
    _ctx_cache[fp] = {"size": st.st_size, "mtime": st.st_mtime, "val": val}
    return val


def _context_left_uncached(fp):
    """Estimated % of the model's context window still free, from the LAST
    main-agent assistant record: its usage (input + cache read + cache
    creation) is the size of the prompt Claude last saw ≈ the current
    conversation context. An estimate (autocompact buffers etc. are not
    modeled); None when the tail holds no usable record."""
    tail = _read_tail(fp, TAIL_BIG)
    if tail is None:
        return None
    for d in _records_newest_first(tail):
        if d.get("isSidechain") or d.get("type") != "assistant":
            continue
        msg = d.get("message") or {}
        u = msg.get("usage") or {}
        used = ((u.get("input_tokens") or 0)
                + (u.get("cache_read_input_tokens") or 0)
                + (u.get("cache_creation_input_tokens") or 0))
        if used:
            win = _context_window(msg.get("model"))
            return max(0.0, min(100.0, 100.0 * (win - used) / win))
    return None


def _track_close_times(alive_ids, dead_recent):
    """Widget-observed close times, {sid: unix_ts} for `dead_recent`.
    A session alive on the previous refresh and gone now closed "just now";
    that moment is remembered in the state file — the fallback (the
    transcript's last write) can be hours earlier when a terminal sat open
    but idle before being closed. A session that reopens is forgotten, so a
    later close gets a fresh timestamp."""
    state = _load_state()
    closed = {k: v for k, v in (state.get("session_closed") or {}).items()}
    prev_alive = set(state.get("session_alive") or [])
    now = time.time()
    for sid in alive_ids:
        closed.pop(sid, None)               # reopened: forget the old close
    for sid in prev_alive:
        if sid not in alive_ids and sid not in closed:
            closed[sid] = now               # observed: alive -> gone
    keep = {sid: t for sid, t in closed.items() if sid in dead_recent}
    if (set(keep) != set(state.get("session_closed") or {})
            or prev_alive != set(alive_ids)):
        _save_state(session_alive=sorted(alive_ids), session_closed=keep)
    return keep


def login_info():
    """Login method the way /status words it: subscription + rate-limit
    tier from the OAuth credentials (values like "max" and
    "default_claude_max_20x"), never the token itself."""
    try:
        with open(CREDENTIALS_FILE, "r", encoding="utf-8") as f:
            oauth = (json.load(f) or {}).get("claudeAiOauth") or {}
    except Exception:
        return None
    sub = (oauth.get("subscriptionType") or "").lower()
    tier = (oauth.get("rateLimitTier") or "").lower()
    if not sub and not tier:
        return None
    label = {"max": "Claude Max", "pro": "Claude Pro", "team": "Claude Team",
             "enterprise": "Claude Enterprise"}.get(sub, sub.capitalize() or "Claude")
    mult = ""
    for part in tier.split("_"):
        if part.endswith("x") and part[:-1].isdigit():
            mult = part
    return f"{label} {mult}".strip()


def _existing(paths):
    return [str(p) for p in paths if p.is_file()]


def session_env(cwd, session_id=None):
    """What /status shows about a session's ENVIRONMENT, from the local
    config files: loaded memory files (CLAUDE.md), MCP servers (project +
    global + .mcp.json), settings files in play, and the project's last
    session metrics when they belong to THIS session (lines +/-, cost)."""
    out = {"memory": [], "mcp": [], "settings": [], "lines": None,
           "last_cost": None, "trusted": None, "install": None,
           "managed": None}
    home = Path.home()
    out["settings"] = _existing([SETTINGS_FILE, CONFIG_HOME / "settings.local.json"])
    # managed (enterprise) settings win over everything; /status lists them
    managed = (Path(os.environ.get("ProgramData", r"C:\ProgramData"))
               / "ClaudeCode" / "managed-settings.json")
    if managed.is_file():
        out["managed"] = str(managed)
    out["memory"] = _existing([CONFIG_HOME / "CLAUDE.md"])
    mcp = []
    if cwd:
        c = Path(cwd)
        out["memory"] += _existing([c / "CLAUDE.md", c / "CLAUDE.local.md",
                                    c / ".claude" / "CLAUDE.md"])
        out["settings"] += _existing([c / ".claude" / "settings.json",
                                      c / ".claude" / "settings.local.json"])
        try:
            with open(c / ".mcp.json", "r", encoding="utf-8") as f:
                mcp += [f"{k} (.mcp.json)" for k in
                        (json.load(f).get("mcpServers") or {})]
        except Exception:
            pass
    try:
        with open(CLAUDE_JSON, "r", encoding="utf-8") as f:
            cj = json.load(f) or {}
        mcp += list((cj.get("mcpServers") or {}).keys())
        out["install"] = cj.get("installMethod")
        if cwd:
            key = os.path.normcase(os.path.normpath(cwd))
            pe = next((v for k, v in (cj.get("projects") or {}).items()
                       if os.path.normcase(os.path.normpath(k)) == key), None) or {}
            mcp += list((pe.get("mcpServers") or {}).keys())
            out["trusted"] = pe.get("hasTrustDialogAccepted")
            if session_id and pe.get("lastSessionId") == session_id:
                out["lines"] = (pe.get("lastLinesAdded"), pe.get("lastLinesRemoved"))
                out["last_cost"] = pe.get("lastCost")
    except Exception:
        pass
    out["mcp"] = mcp
    # short display forms: ~ for the home dir, project-relative for the cwd
    def short(p):
        p = str(p)
        if cwd and p.lower().startswith(str(cwd).lower()):
            return "." + p[len(str(cwd)):]
        if p.lower().startswith(str(home).lower()):
            return "~" + p[len(str(home)):]
        return p
    out["memory"] = [short(p) for p in out["memory"]]
    out["settings"] = [short(p) for p in out["settings"]]
    return out


# ----------------------------------------------------------------------
#  FOCUS TERMINAL — map a session to its terminal window, bring to front
# ----------------------------------------------------------------------

# path -> {"size","mtime","offset","ai_title","cwd"}. The ai-title scan is
# incremental (only bytes appended since last call), so ACTIVE sessions —
# whose files change on every message — no longer trigger a full re-read of
# a multi-MB transcript on every refresh.
_meta_cache = {}
_meta_lock = threading.Lock()   # refresh worker vs focus_terminal threads


def _session_title_and_cwd(fp):
    """(ai_title, cwd) — see _session_meta."""
    m = _session_meta(fp)
    return m["ai_title"], m["cwd"]


def _session_meta(fp):
    """Per-session metadata scraped incrementally from the transcript: the
    AI-generated conversation title (Claude Code sets the terminal title to
    '✳ <aiTitle>'), the working directory and the /color choice (an
    "agent-color" record, written near the end of the file when you run
    /color). Thread-safe: two worker threads doing the incremental offset
    bump concurrently would corrupt the cache record."""
    with _meta_lock:
        return _session_meta_locked(fp)


def _scan_meta(data):
    """Last aiTitle and last agentColor in a chunk of complete lines."""
    title = color = None
    for line in data.decode("utf-8", errors="replace").splitlines():
        if '"ai-title"' in line:
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("type") == "ai-title" and d.get("aiTitle"):
                title = d["aiTitle"]                     # keep the LAST one
        elif '"agent-color"' in line:
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("type") == "agent-color" and d.get("agentColor"):
                color = str(d["agentColor"]).lower()
    return title, color


_EMPTY_META = {"ai_title": None, "cwd": None, "color": None, "entry": None}


def _session_meta_locked(fp):
    try:
        st = os.stat(fp)
    except OSError:
        return dict(_EMPTY_META)
    c = _meta_cache.get(fp)
    if c and c["size"] == st.st_size and c["mtime"] == st.st_mtime:
        return c
    if not (c and st.st_size >= c["offset"]):
        c = {"offset": 0, "ai_title": None, "cwd": None, "color": None,
             "entry": None}
    try:
        with open(fp, "rb") as f:
            if c["offset"] == 0 and st.st_size > TAIL_BIG:
                # cold start on a big transcript (a fresh process, e.g. the
                # --grid CLI): the LAST ai-title (and the /color record) are
                # almost always inside the tail — take them from there
                # instead of scanning a multi-MB file, and fall back to the
                # full scan only when the title isn't there
                start = st.st_size - TAIL_BIG
                f.seek(start)
                data = f.read()
                cut = data.rfind(b"\n") + 1
                title, color = _scan_meta(data[:cut])
                if title:
                    c["ai_title"], c["offset"] = title, start + cut
                    if color:                       # "/color default" resets
                        c["color"] = None if color == "default" else color
            f.seek(c["offset"])
            data = f.read()
        cut = data.rfind(b"\n") + 1
        title, color = _scan_meta(data[:cut])
        if title:
            c["ai_title"] = title
        if color:                                   # "/color default" resets
            c["color"] = None if color == "default" else color
        c["offset"] += cut
        # cwd + entrypoint: every user/assistant record carries both, so
        # the newest one in the tail wins ("cli" = an interactive terminal,
        # "sdk-cli" = a headless / agent run)
        for d in _records_newest_first(_read_tail(fp) or ""):
            if d.get("cwd"):
                c["cwd"] = d["cwd"]
                c["entry"] = d.get("entrypoint") or c.get("entry")
                break
        c["size"], c["mtime"] = c["offset"], st.st_mtime
        if len(_meta_cache) > 500:
            _meta_cache.clear()
        _meta_cache[fp] = c
    except Exception:
        pass
    return c


# Claude Code prefixes the terminal title with a spinner glyph while a session
# is BUSY: · ✢ ✳ ✶ ✺ ✻ ✽ (U+00B7 2722 2733 2736 273A 273B 273D) and, since
# 2.1.x, the half-moon frames ◐ ◑ ◒ ◓ (U+25D0-25D3). Idle sessions carry a
# plain task title. One definition: title matching strips it, the terminal
# grid matches on it.
CLAUDE_GLYPHS = "·✢✳✶✺✻✽◐◑◒◓"

TERMINAL_PROCS = {"windowsterminal.exe", "openconsole.exe", "conhost.exe",
                  "cmd.exe", "powershell.exe", "pwsh.exe", "wt.exe",
                  "wezterm-gui.exe", "alacritty.exe", "mintty.exe",
                  "hyper.exe", "tabby.exe", "code.exe", "cursor.exe"}


def _terminal_ctx():
    """One snapshot of windows + claude processes, reusable across several
    find_terminal_hwnd calls in the same refresh."""
    own = os.getpid()
    wins = [w for w in _enum_windows() if w[1] != own and w[2].strip()]
    proc_name, claude_procs, claude_cwds = {}, [], set()
    try:
        import psutil
        for _, pid, _t in wins:
            if pid not in proc_name:
                try:
                    proc_name[pid] = psutil.Process(pid).name().lower()
                except Exception:
                    proc_name[pid] = ""
        for p in psutil.process_iter(["name"]):
            try:
                if (p.info["name"] or "").lower() in ("claude.exe", "node.exe",
                                                      "bun.exe"):
                    cw = os.path.normcase(os.path.normpath(p.cwd()))
                    claude_procs.append((p, cw))
                    claude_cwds.add(cw)
            except Exception:
                continue
        known = {p.pid for p, _ in claude_procs}
        for r in read_session_registry().values():   # exact pid + cwd
            try:
                if r["pid"] not in known and r.get("cwd"):
                    cw = os.path.normcase(os.path.normpath(r["cwd"]))
                    claude_procs.append((psutil.Process(r["pid"]), cw))
                    claude_cwds.add(cw)
            except Exception:
                continue
    except ImportError:
        pass
    return {"wins": wins, "proc_name": proc_name,
            "claude_procs": claude_procs, "claude_cwds": claude_cwds}


def find_terminal_hwnd(fp, ctx=None):
    """Best-effort session -> terminal window. Window titles are the primary
    key (Windows Terminal hosts every window in ONE process, so the process
    tree can't tell windows apart); the claude.exe process tree is the
    fallback for terminals with one process per window (conhost, VS Code).
    Title matches are restricted to terminal-app windows so a stray File
    Explorer / browser window with a similar name is never raised instead."""
    ai_title, cwd = _session_title_and_cwd(fp)
    if ctx is None:
        ctx = _terminal_ctx()
    wins, proc_name = ctx["wins"], ctx["proc_name"]

    def is_terminal(pid, title):
        head = title.strip()[:1]
        if head and head in CLAUDE_GLYPHS:     # Claude Code's busy marker
            return True
        nm = proc_name.get(pid)
        return nm in TERMINAL_PROCS if nm is not None else True

    twins = [w for w in wins if is_terminal(w[1], w[2])]

    def norm(t):
        return t.strip().lstrip(CLAUDE_GLYPHS + "•* ").strip().lower()

    if ai_title:
        a = ai_title.strip().lower()
        for hwnd, _, title in twins:
            if norm(title) == a:
                return hwnd
        for hwnd, _, title in twins:
            if a in title.lower():
                return hwnd
    if cwd:
        parts = [p for p in Path(cwd).parts if p and ":" not in p]
        all_variants = []                       # last dir first, then parent
        for base in reversed(parts[-2:]):
            all_variants.append({base.lower(), base.replace("_", " ").lower(),
                                 base.replace("-", " ").lower()})
        # every exact-title attempt before any (risky) substring attempt
        for variants in all_variants:
            for hwnd, _, title in twins:
                if norm(title) in variants:
                    return hwnd
        for variants in all_variants:
            for hwnd, _, title in twins:
                tl = title.lower()
                if any(v in tl for v in variants):
                    return hwnd
        tgt = os.path.normcase(os.path.normpath(cwd))
        first_win = {}
        for hwnd, pid, _t in wins:
            first_win.setdefault(pid, hwnd)
        for p, cw in ctx["claude_procs"]:
            if cw != tgt:
                continue
            try:
                for anc in p.parents():
                    if anc.pid in first_win:
                        return first_win[anc.pid]
            except Exception:
                continue
    return None


# ----------------------------------------------------------------------
#  TERMINAL GRID — snap every Claude Code terminal onto one monitor
# ----------------------------------------------------------------------
#  Ported from claudew.ps1 (realmf): monitors numbered left-to-right, an
#  aspect-aware column choice, and VERIFIED placement — restore minimized
#  windows and wait, move by the DWM *visible* frame (not the window rect
#  with its invisible resize border), re-measure and retry with fresh
#  margins. The Tk UI stays system-DPI aware; the grid runs on a worker
#  thread under a per-monitor-v2 DPI context so every coordinate here is a
#  physical pixel on every monitor. Only whole windows can move: several
#  sessions as TABS of one Windows Terminal window count as one window.
#  Sessions are found two ways, unioned: window titles (busy glyph or
#  "claude") and the widget's own session -> window matches, which also
#  catch IDLE sessions whose title is a plain task name — no "remembered
#  handles" state file needed.

GRID_CLASSES = {"CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass"}
GRID_PROCS = ((TERMINAL_PROCS - {"code.exe", "cursor.exe"})   # editors aren't
              | {"contour.exe", "rio.exe"})                   # terminals here


def find_claude_terminals(ctx=None, known=()):
    """Visible terminal windows that belong to Claude Code: the title starts
    with a busy glyph or contains "claude", plus every hwnd in `known` (the
    session -> window matches, which also catch IDLE sessions). Cloaked
    windows (other virtual desktops) are skipped and only real terminal apps
    qualify — a browser tab titled "Claude" or a VS Code window never moves.
    Sorted by hwnd: arbitrary but STABLE, so windows keep their cell across
    repeated runs instead of reshuffling whenever a title changes."""
    if os.name != "nt":
        return []
    u, d = _grid_api()
    ctx = ctx or _terminal_ctx()
    known = set(known)
    out = []
    for hwnd, pid, title in ctx["wins"]:
        t = title.strip()
        head = t[:1]
        if not (hwnd in known or "claude" in t.lower()
                or (head and head in CLAUDE_GLYPHS)):
            continue
        if _is_cloaked(d, hwnd):
            continue
        cls = _win_class(u, hwnd)
        if (cls not in GRID_CLASSES
                and ctx["proc_name"].get(pid) not in GRID_PROCS):
            continue
        out.append((hwnd, t))
    out.sort(key=lambda w: w[0])
    return out


def recent_session_files(hours=IDLE_HOURS):
    """Main transcripts (no subagent files) written in the last N hours —
    the cheap, parse-free input for the CLI's session -> window matching."""
    if not CLAUDE_DIR.exists():
        return []
    cutoff = time.time() - hours * 3600
    out = []
    for fp in glob.glob(str(CLAUDE_DIR / "*" / "*.jsonl")):
        try:
            if os.path.getmtime(fp) >= cutoff:
                out.append(fp)
        except OSError:
            continue
    return out


def grid_terminals(monitor=0, cols=0, gap=8, session_files=(),
                   anchor_hwnd=None, dry_run=False, glide="off", fx=False):
    """Snap every Claude Code terminal into a grid. `monitor` is 1-based,
    left-to-right; 0 = the monitor hosting `anchor_hwnd` (the widget), else
    the primary one. `session_files` are transcript paths whose terminals
    must be included even when their title matches nothing. `glide`:
    "off" (teleport), "line" or "arc" — see glide_all; `fx` plays the
    overlay show while the windows travel. Never raises.
    Result: {"error": None | "none" | ("nomon", asked, have) | str,
             "n", "ok", "failed": [(title, why)], "placed": [(row, col,
             title)], "cols", "rows", "monitor", "monitor_name"}"""
    res = {"error": None, "n": 0, "ok": 0, "failed": [], "placed": [],
           "cols": 0, "rows": 0, "monitor": 0, "monitor_name": ""}
    if os.name != "nt":
        res["error"] = "Windows only"
        return res
    prev = _thread_dpi_v2()
    try:
        u, d = _grid_api()
        mons = list_monitors()
        if not mons:
            res["error"] = "no monitors"
            return res
        idx = int(monitor or 0)
        if idx <= 0 and anchor_hwnd:
            try:
                hm = u.MonitorFromWindow(anchor_hwnd, 2)   # DEFAULTTONEAREST
                idx = next((i + 1 for i, m in enumerate(mons)
                            if m["hmon"] == hm), 0)
            except Exception:
                idx = 0
        if idx <= 0:
            idx = next((i + 1 for i, m in enumerate(mons) if m["primary"]), 1)
        if idx > len(mons):
            res["error"] = ("nomon", idx, len(mons))
            return res
        mon = mons[idx - 1]
        res["monitor"], res["monitor_name"] = idx, mon["name"]

        ctx = _terminal_ctx()
        known = set()
        for fp in session_files:
            try:
                h = find_terminal_hwnd(fp, ctx)
            except Exception:
                h = None
            if h:
                known.add(h)
        wins = find_claude_terminals(ctx, known)
        n = res["n"] = len(wins)
        if not n:
            res["error"] = "none"
            return res

        l, t, r, b = mon["work"]                       # excludes the taskbar
        aw, ah = r - l, b - t
        gap = max(0, int(gap))
        c, rows = grid_layout(n, aw, ah, gap, cols)
        res["cols"], res["rows"] = c, rows
        cell_w = max(50, (aw - gap * (c + 1)) // c)
        cell_h = max(50, (ah - gap * (rows + 1)) // rows)
        slots = [(l + gap + (i % c) * (cell_w + gap),
                  t + gap + (i // c) * (cell_h + gap)) for i in range(n)]
        if not dry_run and fx:
            # the show: fire-and-forget overlay on the target monitor,
            # playing while the windows travel — never blocks the snap
            play_grid_fx({"x": l, "y": t, "w": aw, "h": ah},
                         [(x, y, cell_w, cell_h) for x, y in slots], n)
        if not dry_run and glide in ("arc", "line"):
            glide_all(u, d,
                      [(wins[i][0], slots[i][0], slots[i][1])
                       for i in range(n)], cell_w, cell_h, glide)
        for i, (hwnd, title) in enumerate(wins):
            col, row = i % c, i // c
            x, y = slots[i]
            if dry_run:
                res["ok"] += 1
                res["placed"].append((row + 1, col + 1, title))
                continue
            err = _place_verified(u, d, hwnd, x, y, cell_w, cell_h)
            if err:
                res["failed"].append((title, err))
            else:
                res["ok"] += 1
                res["placed"].append((row + 1, col + 1, title))
        return res
    except Exception as ex:
        res["error"] = f"{type(ex).__name__}: {ex}"
        return res
    finally:
        _thread_dpi_restore(prev)


# /color names as Claude Code spells them (red, blue, green, yellow, purple,
# orange, pink, cyan; "default" clears) -> hex readable on dark and light
# themes. Unknown names hash into the palette; sessions without a /color get
# the least-used palette color.
COLOR_NAMES = {"blue": "#5db2ff", "red": "#f0686b", "pink": "#f078c8",
               "green": "#7bc47f", "yellow": "#e6c84c", "purple": "#a78bfa",
               "orange": "#e8a23c", "cyan": "#22d3ee", "magenta": "#d65ad6",
               "teal": "#2dd4bf", "white": "#e8e6e3", "gray": "#9a9aa6",
               "grey": "#9a9aa6"}
PALETTE = ["#5db2ff", "#f0686b", "#7bc47f", "#e6c84c", "#a78bfa", "#e8a23c",
           "#22d3ee", "#f078c8", "#2dd4bf", "#d65ad6"]


def assign_session_colors(rows):
    """Give every row an identity color (row["color_hex"]): the session's
    own /color when it has one (Claude Code writes an agent-color record
    into the transcript), else a palette color assigned once per session id
    and remembered in the state file — so it survives the session going
    idle and widget restarts. Assignments for sessions no longer listed are
    pruned; nothing is written when nothing changed."""
    saved = dict(_load_state().get("session_colors") or {})
    keep, changed = {}, False
    used = [COLOR_NAMES.get(r.get("color") or "") for r in rows]
    for r in rows:
        name = r.get("color")
        if name:
            hexv = (COLOR_NAMES.get(name)
                    or PALETTE[sum(map(ord, name)) % len(PALETTE)])
        elif r["id"] in saved:
            hexv = saved[r["id"]]
        else:
            hexv = min(PALETTE, key=lambda c: (used.count(c), PALETTE.index(c)))
            changed = True
        used.append(hexv)
        r["color_hex"] = hexv
        if not name:
            keep[r["id"]] = hexv
    if changed or set(keep) != set(saved):
        _save_state(session_colors=keep)


def _is_subagent_file(fp):
    return "subagents" in Path(fp).parts[-3:-1]


def total_tokens(e):
    return e["in"] + e["out"] + e["cache_w"] + e["cache_r"]


def build_blocks(entries):
    blocks, cur = [], None
    gap = timedelta(hours=BLOCK_HOURS)
    for e in entries:
        if cur is None or e["ts"] >= cur["end"]:
            start = e["ts"].replace(minute=0, second=0, microsecond=0)
            cur = {"start": start, "end": start + gap, "entries": []}
            blocks.append(cur)
        cur["entries"].append(e)
    return blocks


def summarize(entries):
    s = {"tokens": 0, "msgs": 0, "cost": 0.0, "models": set(), "sessions": set()}
    for e in entries:
        s["tokens"] += total_tokens(e)
        s["msgs"] += 1
        s["cost"] += _entry_cost(e)
        if e["model"]:
            s["models"].add(_model_family(e["model"]))
        s["sessions"].add(e["session"])
    return s


def _proj_name(project):
    parts = project.split("-")
    return "-".join(parts[-2:]) if len(parts) > 2 else project


def compute_stats():
    now = datetime.now(timezone.utc)
    account = read_account()
    version = account["version"] if account else "2.0.0"
    official, off_err = fetch_official_usage(version)

    entries = collect_entries()
    save_entries_cache()                 # throttled; runs on the worker
    stats = {"ok": bool(entries), "now": now, "account": account,
             "official": official, "official_error": off_err,
             "tools": detect_tools()}
    if not entries:
        return stats

    blocks = build_blocks(entries)
    cur_block = blocks[-1] if blocks and now < blocks[-1]["end"] else None

    blk = {"source": "local", "tokens": 0, "msgs": 0, "burn_per_min": 0,
           "pct": None, "reset_at": None, "mins_left": None}
    if cur_block:
        bsum = summarize(cur_block["entries"])
        elapsed = (now - cur_block["start"]).total_seconds() / 60
        blk.update(tokens=bsum["tokens"], msgs=bsum["msgs"],
                   burn_per_min=bsum["tokens"] / elapsed if elapsed > 1 else 0,
                   reset_at=cur_block["end"].astimezone(),
                   mins_left=max(0, (cur_block["end"] - now).total_seconds() / 60))
    if official and official.get("five_hour"):
        fh = official["five_hour"]
        blk["source"] = "official"
        blk["pct"] = fh["pct"]
        if fh["resets_at"]:
            blk["reset_at"] = fh["resets_at"].astimezone()
            blk["mins_left"] = max(0, (fh["resets_at"] - now).total_seconds() / 60)
    else:
        # No live official 5h window (e.g. no active terminal, or the token
        # can't be refreshed right now). Keep showing the last remembered
        # window and count down to its saved reset time, until it elapses.
        snap = load_official_snapshot()
        if snap and snap["resets_at"] > now:
            blk["source"] = "official_cached"
            blk["pct"] = snap["pct"]
            blk["reset_at"] = snap["resets_at"].astimezone()
            blk["mins_left"] = max(0, (snap["resets_at"] - now).total_seconds() / 60)
        elif cur_block:
            done = blocks[:-1]
            hist_max = max((summarize(b["entries"])["tokens"] for b in done), default=0)
            if hist_max:
                blk["pct"] = min(100.0, 100.0 * blk["tokens"] / hist_max)
    stats["block"] = blk if (cur_block or blk["pct"] is not None) else None

    week_entries = [e for e in entries if now - e["ts"] <= timedelta(days=7)]
    wk = summarize(week_entries)
    wk["pct"] = wk["reset_at"] = None
    wk["fable_pct"] = wk["opus_pct"] = wk["sonnet_pct"] = None
    if official:
        wk["fable_pct"] = (official.get("fable") or {}).get("pct")
        wk["opus_pct"] = (official.get("seven_day_opus") or {}).get("pct")
        wk["sonnet_pct"] = (official.get("seven_day_sonnet") or {}).get("pct")
    wk["official_ok"] = official is not None
    # local Fable estimate: the API doesn't expose a per-model Fable bucket
    # (yet), but the transcripts carry the model id on every entry — show
    # the real share of this week's tokens instead of a misleading "0%"
    fable_tok = sum(total_tokens(e) for e in week_entries
                    if _model_family(e["model"]) == "fable")
    wk["fable_local_tok"] = fable_tok
    wk["fable_local_share"] = (100.0 * fable_tok / wk["tokens"]
                               if wk["tokens"] else 0.0)
    if official and official.get("seven_day"):
        wk["pct"] = official["seven_day"]["pct"]
        if official["seven_day"]["resets_at"]:
            wk["reset_at"] = official["seven_day"]["resets_at"].astimezone()
    stats["week"] = wk

    local_midnight = datetime.now().astimezone().replace(
        hour=0, minute=0, second=0, microsecond=0)
    midnight_utc = local_midnight.astimezone(timezone.utc)
    stats["today"] = summarize(          # compare in UTC: one conversion,
        [e for e in entries if e["ts"] >= midnight_utc])   # not one/entry
    stats["total"] = summarize(entries)
    stats["first_day"] = entries[0]["ts"].astimezone()

    # A session = its main transcript + any subagent transcripts under
    # <session>/subagents/. Subagent files feed tokens and "last wrote" time
    # but are NEVER the session's file: their records are all sidechain, so
    # session_status() saw "nothing" and reported a false "answered" (toast!)
    # while a subagent ran, the ai-title lookup found no title, and the
    # /status popup came up nearly empty.
    by_session = {}
    for e in entries:
        s = by_session.setdefault(e["session"], {"entries": [], "mtime": 0,
                                                 "project": e["project"],
                                                 "file": e["file"],
                                                 "main": None})
        s["entries"].append(e)
        if e["file_mtime"] > s["mtime"]:
            s["mtime"], s["file"] = e["file_mtime"], e["file"]
        if not _is_subagent_file(e["file"]):
            s["main"], s["project"] = e["file"], e["project"]
    for s in by_session.values():
        if s["main"]:
            s["file"] = s["main"]

    def sess_info(sid, s, status):
        ssum = summarize(s["entries"])
        split = {k: sum(e[k] for e in s["entries"])
                 for k in ("in", "out", "cache_w", "cache_r")}
        meta = _session_meta(s["file"])
        ai_title, cwd = meta["ai_title"], meta["cwd"]
        return {"id": sid, "project": _proj_name(s["project"]),
                "color": meta["color"],          # /color name, if ever set
                "tokens": ssum["tokens"], "msgs": ssum["msgs"],
                "cost": ssum["cost"], "split": split,
                "models": ", ".join(sorted(ssum["models"])) or "-",
                "file": s["file"], "status": status,
                "idle_min": (time.time() - s["mtime"]) / 60,
                # both row labels (F3 picks) + the folder for right-click
                "title": ai_title[:30].rstrip() if ai_title else None,
                "folder": Path(cwd).name[:30].rstrip() if cwd else None,
                "cwd": cwd, "ctx_left": context_left_pct(s["file"])}

    cutoff = time.time() - ACTIVE_MINUTES * 60
    idle_cutoff = time.time() - IDLE_HOURS * 3600
    ordered = sorted(by_session.items(), key=lambda kv: -kv[1]["mtime"])
    active_cand = [(sid, s) for sid, s in ordered if s["mtime"] >= cutoff]
    idle_cand = [(sid, s) for sid, s in ordered
                 if idle_cutoff <= s["mtime"] < cutoff][:6]
    ctx = _terminal_ctx() if (active_cand or idle_cand) else None
    reg = read_session_registry()     # authoritative where present

    def is_alive(sid, cwd, fp):
        if sid in reg:                # its claude process is running
            return True
        return ((cwd and os.path.normcase(os.path.normpath(cwd))
                 in ctx["claude_cwds"])
                or find_terminal_hwnd(fp, ctx) is not None)

    def with_live(info):
        r = reg.get(info["id"]) or {}
        info["name"], info["pid"] = r.get("name"), r.get("pid")
        info["live"] = r.get("status")
        return info

    # Three DISJOINT views: ACTIVE = alive and wrote in the last 10 min;
    # IDLE = alive, wrote in the last 24 h; RECENTLY CLOSED = dead, wrote in
    # the last CLOSED_DAYS days. A session that wrote a minute ago but whose
    # terminal is already gone lands straight in RECENTLY CLOSED.
    stats["sessions"] = []
    alive_ids = set()
    for sid, s in active_cand:
        _ai, cwd = _session_title_and_cwd(s["file"])
        if is_alive(sid, cwd, s["file"]):
            alive_ids.add(sid)
            live = (reg.get(sid) or {}).get("status")
            stats["sessions"].append(with_live(
                sess_info(sid, s, session_status(s["file"], live))))
    # NOT capped here: notification baselines (check_transitions) must see
    # every active session; the UI caps what it DISPLAYS to 4 rows

    idle_rows = []
    for sid, s in idle_cand:
        _ai, cwd = _session_title_and_cwd(s["file"])
        if is_alive(sid, cwd, s["file"]):
            alive_ids.add(sid)
            idle_rows.append(with_live(sess_info(sid, s, "standby")))
    stats["idle_sessions"] = idle_rows[:6]

    # Recently closed: everything with recent activity whose session is
    # neither alive above nor in the live registry. Sorted by the close
    # moment the widget OBSERVED (alive on one refresh, gone on the next),
    # with the transcript's last write as the fallback for closes it never
    # saw. sess_info (with its tail reads) runs only for the displayed few.
    closed_cutoff = time.time() - CLOSED_DAYS * 86400
    dead = {}
    for sid, s in ordered:
        if (sid in alive_ids or sid in reg or sid in dead
                or s["mtime"] < closed_cutoff):
            continue
        dead[sid] = s
    closed_map = _track_close_times(alive_ids, set(dead))
    closed_rows = []
    for sid, s in sorted(dead.items(),
                         key=lambda kv: -(closed_map.get(kv[0])
                                          or kv[1]["mtime"])):
        if len(closed_rows) >= 6:
            break
        meta = _session_meta(s["file"])       # cached, ~free when warm
        # YOUR closed terminals only: an interactive session ("cli" — agent
        # and headless runs are "sdk-cli") whose project folder still
        # exists on disk
        if meta["entry"] != "cli":
            continue
        if not (meta["cwd"] and os.path.isdir(meta["cwd"])):
            continue
        info = with_live(sess_info(sid, s, "closed"))
        info["closed_at"] = closed_map.get(sid) or s["mtime"]
        closed_rows.append(info)
    stats["closed_sessions"] = closed_rows
    assign_session_colors(stats["sessions"] + stats["idle_sessions"]
                          + stats["closed_sessions"])
    return stats


# ----------------------------------------------------------------------
#  Formatting
# ----------------------------------------------------------------------

def fmt_tok(n):
    if n >= 1_000_000_000:
        return f"{n/1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"{n/1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n/1_000:.1f}K"
    return str(n)


def _dow(dt):
    """Localized day-of-week abbreviation — strftime %a is always English,
    which looked wrong in the 5 non-English UI languages."""
    try:
        return tr("dow").split()[dt.weekday()]
    except Exception:
        return f"{dt:%a}"


def fmt_time_left(mins):
    if mins is None:
        return ""
    h, m = int(mins // 60), int(mins % 60)
    if h >= 24:
        return f"{h//24}{tr('day_suffix')} {h%24}h"
    return f"{h}h {m:02d}m" if h else f"{m}m"


# ----------------------------------------------------------------------
#  THEMES — color palettes (data; the live palette lives in the UI)
# ----------------------------------------------------------------------

# Color themes (cycle with F6). Every color the UI uses is a role here, so a
# theme switch can recolor live by remapping old->new across the widget tree.
# Keep all 16 values within a theme distinct (the remap keys on color value).
THEMES = [
    {"name": "Charcoal", "bg": "#1a1a1f", "card": "#26262e", "fg": "#e8e6e3",
     "dim": "#8a8a96", "accent": "#d97757", "good": "#7bc47f", "warn": "#e6c84c",
     "bad": "#e05c5c", "blue": "#5db2ff", "orange": "#e8a23c", "closed": "#6f6f7a",
     "bar": "#3a3a44", "footer": "#55555f", "close": "#b05050", "tip": "#2e2e38",
     "toast": "#202028"},
    {"name": "High Contrast", "bg": "#000000", "card": "#161620", "fg": "#ffffff",
     "dim": "#d2d2da", "accent": "#ff9a6a", "good": "#84e08f", "warn": "#ffe04a",
     "bad": "#ff6b6b", "blue": "#74c4ff", "orange": "#ffb74d", "closed": "#b8b8c4",
     "bar": "#4a4a58", "footer": "#c4c4d0", "close": "#ff5a5a", "tip": "#2c2c38",
     "toast": "#0c0c12"},
    {"name": "Midnight", "bg": "#0e1322", "card": "#19203a", "fg": "#e6ecf7",
     "dim": "#8d97b4", "accent": "#6aa8ff", "good": "#6fd08c", "warn": "#e8c860",
     "bad": "#f0686b", "blue": "#5db2ff", "orange": "#f0a64c", "closed": "#5d6680",
     "bar": "#283250", "footer": "#5c668a", "close": "#d06669", "tip": "#1e2640",
     "toast": "#0a0f1c"},
    {"name": "Nord", "bg": "#2e3440", "card": "#3b4252", "fg": "#eceff4",
     "dim": "#9aa3b5", "accent": "#88c0d0", "good": "#a3be8c", "warn": "#ebcb8b",
     "bad": "#bf616a", "blue": "#81a1c1", "orange": "#d08770", "closed": "#6b7488",
     "bar": "#4c566a", "footer": "#767f94", "close": "#a85460", "tip": "#434c5e",
     "toast": "#272c36"},
    {"name": "Daylight", "bg": "#f4f4f2", "card": "#ffffff", "fg": "#1a1a20",
     "dim": "#5e5e68", "accent": "#c2410c", "good": "#2e7d32", "warn": "#a9760b",
     "bad": "#c62828", "blue": "#1565c0", "orange": "#cc6a1f", "closed": "#9aa0a8",
     "bar": "#d6d6d2", "footer": "#7a7a82", "close": "#b03030", "tip": "#eef0ee",
     "toast": "#fbfbf9"},
]

