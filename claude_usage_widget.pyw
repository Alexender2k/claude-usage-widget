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
"""

import json
import os
import sys
import glob
import time
import shutil
import threading
import subprocess
import webbrowser
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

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
CLAUDE_JSON = Path.home() / ".claude.json"

REFRESH_SECONDS = 30      # UI / local data refresh
OFFICIAL_REFRESH = 300    # official API: max once per 5 min (anti-429)
CCUSAGE_REFRESH = 600     # ccusage rerun: max once per 10 min
CCUSAGE_VERSION = "20.0.14"   # pinned npm version (supply-chain hygiene)
ACTIVE_MINUTES = 10       # a session is "active" if it wrote in the last N min
IDLE_HOURS = 24           # idle list: sessions that wrote in the last N hours
BLOCK_HOURS = 5
STATUS_POLL_SECONDS = 5   # fast re-check of active session status (cheap tail read)
PENDING_TOOL_SECS = 60    # assistant tool_use older than this => likely waiting
                          # for YOUR approval (or a very long-running tool)
APP_VERSION = "4.3.0"     # single source of truth (version_info.txt mirrors it)
STATUSPAGE_REFRESH = 60   # status.claude.com poll: once per minute
STATUSPAGE_URL = "https://status.claude.com"
KOFI_URL = "https://ko-fi.com/alexandrudraghici"

# Indicative USD prices / 1M tokens (estimates only)
PRICING = {
    "opus":   {"in": 15.0, "out": 75.0, "cache_w": 18.75, "cache_r": 1.50},
    "sonnet": {"in": 3.0,  "out": 15.0, "cache_w": 3.75,  "cache_r": 0.30},
    "haiku":  {"in": 1.0,  "out": 5.0,  "cache_w": 1.25,  "cache_r": 0.10},
    # Fable/Mythos public pricing isn't published; approximate with Opus
    # (a Mythos-class tier above Opus) so cost estimates don't undercount
    "fable":  {"in": 15.0, "out": 75.0, "cache_w": 18.75, "cache_r": 1.50},
}

DEFAULT_CONFIG = {"x": 100, "y": 100, "always_on_top": True,
                  "opacity": 0.96, "language": "en", "show_in_taskbar": True,
                  "notifications": True, "notify_sound": True,
                  "notify_usage": True, "notify_window_end": True,
                  "refresh_seconds": 30, "status_indicator": True,
                  "theme": 0, "widget_shown": False, "widget_scale": 1.0,
                  "widget_x": None, "widget_y": None, "widget_pinned": True,
                  "widget_lo": 60, "widget_hi": 85}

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
        "toggle_idle": "idle: {n} ⇄",
        "toggle_active": "active: {n} ⇄",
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
        "toggle_idle": "inactive: {n} ⇄",
        "toggle_active": "active: {n} ⇄",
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
        "toggle_idle": "inactives : {n} ⇄",
        "toggle_active": "actives : {n} ⇄",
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
        "toggle_idle": "inaktiv: {n} ⇄",
        "toggle_active": "aktiv: {n} ⇄",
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
        "toggle_idle": "inattive: {n} ⇄",
        "toggle_active": "attive: {n} ⇄",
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
        "toggle_idle": "inactivas: {n} ⇄",
        "toggle_active": "activas: {n} ⇄",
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
        sl = s.get("statusLine")
        if sl:
            statusline = "statusline" in json.dumps(sl).lower()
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


def save_official_snapshot(pct, resets_at):
    """Remember the last known 5-hour window (percentage + reset time) so the
    card can keep counting down even when no terminal is active and the API no
    longer reports a live window."""
    if resets_at is None:
        return
    payload = {"five_hour": {"pct": pct, "resets_at": resets_at.isoformat()}}
    for path in (STATE_FILE, FALLBACK_STATE):
        try:
            _atomic_json_write(path, payload)
            return
        except Exception:
            continue


def load_official_snapshot():
    """Return {"pct", "resets_at" (UTC datetime)} from the last saved window,
    or None if nothing was remembered yet / the file is unreadable."""
    for path in (STATE_FILE, FALLBACK_STATE):
        try:
            with open(path, "r", encoding="utf-8") as f:
                fh = (json.load(f) or {}).get("five_hour") or {}
            resets_at = _parse_ts(fh.get("resets_at"))
            if fh.get("pct") is not None and resets_at:
                return {"pct": float(fh["pct"]), "resets_at": resets_at}
        except Exception:
            continue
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

    data = {"five_hour": period("five_hour"),
            "seven_day": period("seven_day"),
            "seven_day_sonnet": (period("seven_day_sonnet")
                                 or scoped_limit("sonnet")),
            "seven_day_opus": (period("seven_day_opus")
                               or scoped_limit("opus")),
            "fable": (find_period("fable", "mythos")
                      or scoped_limit("fable", "mythos"))}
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


def _model_family(model):
    m = (model or "").lower()
    if "fable" in m or "mythos" in m:
        return "fable"
    for fam in ("opus", "sonnet", "haiku"):
        if fam in m:
            return fam
    return "sonnet"


def _entry_cost(e):
    p = PRICING[_model_family(e["model"])]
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


def collect_entries(_rescan=False):
    entries = []
    if not CLAUDE_DIR.exists():
        return entries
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
        del _entries_cache[gone]
    if dirty and not _rescan:
        _entries_cache.clear()
        _entries_seen.clear()
        return collect_entries(_rescan=True)    # rare; runs on the worker
    entries.sort(key=lambda e: e["ts"])
    return entries


def session_status(fp):
    """Infer what a session's terminal is doing from the tail of its JSONL.

    Returns "thinking" | "needs_you" | "answered" (best-effort heuristic):
      - last record is a user prompt / tool result  -> Claude is generating
      - last record is assistant calling a tool and nothing followed for
        PENDING_TOOL_SECS -> almost always a permission prompt waiting for
        the user (rarely: a genuinely long-running tool)
      - last record is assistant text -> turn finished, answer delivered
    Sidechain (subagent) records are skipped: a subagent finishing its text
    does not mean the main agent's turn is over.
    """
    try:
        size = os.path.getsize(fp)
        with open(fp, "rb") as f:
            f.seek(max(0, size - 65536))
            tail = f.read().decode("utf-8", errors="replace")
        for line in reversed(tail.splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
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
        return None     # transient I/O error: caller keeps the LAST status
                        # (returning "answered" here fired false toasts)
    return "answered"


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
    """The AI-generated conversation title (Claude Code sets the terminal
    title to '✳ <aiTitle>') and the session's working directory. Thread-safe:
    two worker threads doing the incremental offset bump concurrently would
    corrupt the cache record (offset past EOF / skipped ai-title lines)."""
    with _meta_lock:
        return _session_title_and_cwd_locked(fp)


def _session_title_and_cwd_locked(fp):
    try:
        st = os.stat(fp)
    except OSError:
        return None, None
    c = _meta_cache.get(fp)
    if c and c["size"] == st.st_size and c["mtime"] == st.st_mtime:
        return c["ai_title"], c["cwd"]
    if not (c and st.st_size >= c["offset"]):
        c = {"offset": 0, "ai_title": None, "cwd": None}
    try:
        with open(fp, "rb") as f:
            f.seek(c["offset"])
            data = f.read()
        cut = data.rfind(b"\n") + 1
        for line in data[:cut].decode("utf-8", errors="replace").splitlines():
            if '"ai-title"' not in line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("type") == "ai-title" and d.get("aiTitle"):
                c["ai_title"] = d["aiTitle"]         # keep the LAST one
        c["offset"] += cut
        # cwd: cheap fixed-size tail read (records carry it on every line)
        with open(fp, "rb") as f:
            f.seek(max(0, st.st_size - 65536))
            tail = f.read().decode("utf-8", errors="replace")
        for line in reversed(tail.splitlines()):
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("cwd"):
                c["cwd"] = d["cwd"]
                break
        c["size"], c["mtime"] = c["offset"], st.st_mtime
        if len(_meta_cache) > 500:
            _meta_cache.clear()
        _meta_cache[fp] = c
    except Exception:
        pass
    return c["ai_title"], c["cwd"]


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


def _bring_to_front(hwnd):
    import ctypes
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)          # SW_RESTORE
    user32.SetForegroundWindow(hwnd)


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
        if "✳" in title:                       # Claude Code's title marker
            return True
        nm = proc_name.get(pid)
        return nm in TERMINAL_PROCS if nm is not None else True

    twins = [w for w in wins if is_terminal(w[1], w[2])]

    def norm(t):
        return t.strip().lstrip("✳✶✻✽·•* ").strip().lower()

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
    stats["today"] = summarize(
        [e for e in entries if e["ts"].astimezone() >= local_midnight])
    stats["total"] = summarize(entries)
    stats["first_day"] = entries[0]["ts"].astimezone()

    by_session = {}
    for e in entries:
        s = by_session.setdefault(e["session"], {"entries": [], "mtime": 0,
                                                 "project": e["project"],
                                                 "file": e["file"]})
        s["entries"].append(e)
        if e["file_mtime"] > s["mtime"]:
            s["mtime"], s["file"] = e["file_mtime"], e["file"]

    def sess_info(sid, s, status):
        ssum = summarize(s["entries"])
        return {"id": sid, "project": _proj_name(s["project"]),
                "tokens": ssum["tokens"], "msgs": ssum["msgs"],
                "models": ", ".join(sorted(ssum["models"])) or "-",
                "file": s["file"], "status": status,
                "idle_min": (time.time() - s["mtime"]) / 60}

    cutoff = time.time() - ACTIVE_MINUTES * 60
    idle_cutoff = time.time() - IDLE_HOURS * 3600
    ordered = sorted(by_session.items(), key=lambda kv: -kv[1]["mtime"])
    active_cand = [(sid, s) for sid, s in ordered if s["mtime"] >= cutoff]
    idle_cand = [(sid, s) for sid, s in ordered
                 if idle_cutoff <= s["mtime"] < cutoff][:6]
    ctx = _terminal_ctx() if (active_cand or idle_cand) else None

    def is_alive(cwd, fp):
        return ((cwd and os.path.normcase(os.path.normpath(cwd))
                 in ctx["claude_cwds"])
                or find_terminal_hwnd(fp, ctx) is not None)

    def closed_row(sid, s):
        # gray "closed" row: the terminal's title (or its folder) beats the
        # munged project name ("C-", "rec-sim") at telling old terminals apart
        ai_title, cwd = _session_title_and_cwd(s["file"])
        info = sess_info(sid, s, "closed")
        info["display"] = (ai_title[:30] if ai_title
                           else (Path(cwd).name[:30] if cwd else None))
        return info

    # Active = wrote recently AND the terminal is still alive. A session that
    # wrote in the last 10 min but whose terminal/process is already gone
    # (just closed) is demoted to the idle list as "closed", instead of
    # lingering as a fake-active row.
    stats["sessions"], demoted = [], []
    for sid, s in active_cand:
        _ai, cwd = _session_title_and_cwd(s["file"])
        if is_alive(cwd, s["file"]):
            stats["sessions"].append(sess_info(sid, s, session_status(s["file"])))
        else:
            demoted.append(closed_row(sid, s))
    # NOT capped here: notification baselines (check_transitions) must see
    # every active session; the UI caps what it DISPLAYS to 4 rows

    idle_rows = []
    for sid, s in idle_cand:
        ai_title, cwd = _session_title_and_cwd(s["file"])
        alive = is_alive(cwd, s["file"])
        info = sess_info(sid, s, "standby" if alive else "closed")
        info["display"] = (ai_title[:30] if ai_title
                           else (Path(cwd).name[:30] if cwd else None))
        idle_rows.append(info)
    # demoted rows wrote more recently than any idle_cand, so they sort first
    stats["idle_sessions"] = (demoted + idle_rows)[:6]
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
#  UI — tkinter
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

# Live palette (mutated by apply_theme_globals). The rest of the UI reads these.
BG = BG_CARD = FG = FG_DIM = ACCENT = GOOD = WARN = BAD = ORANGE = None
BAR = FOOTER_FG = CLOSE_FG = TIP_BG = TOAST_BG = None
ST_COLOR = {}
ST_LABEL = {"thinking": "st_thinking", "needs_you": "st_needs",
            "answered": "st_answered", "standby": "st_standby",
            "closed": "st_closed"}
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
                "closed": t["closed"]}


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


def render_widget_face(D, pct5, left, pct7, status_col, pinned, lo, hi):
    """Return (PIL RGBA image DxD, regions). regions: control hit-boxes in
    final pixel coords for click dispatch."""
    from PIL import Image, ImageDraw
    S = 4
    big = D * S
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cx = big / 2
    col = _grad_color(pct5, lo, hi) if pct5 is not None else _rgba(FG_DIM)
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
              -90 + 360 * min(pct5, 100) / 100, fill=col, width=w)
    # inner ring: the 7-DAY fill, in the same color the main window's weekly
    # progress bar uses (outer ring stays the 5-hour window)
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
    s = f"{int(round(pct5))}" if pct5 is not None else "—"
    bbn = d.textbbox((0, 0), s, font=NUM)
    nw, nh = bbn[2] - bbn[0], bbn[3] - bbn[1]
    bbp = d.textbbox((0, 0), "%", font=PCT)
    pw = bbp[2] - bbp[0]
    gap = big * 0.015
    x0 = cx - (nw + gap + pw) / 2
    ntop = cy_big - nh / 2
    d.text((x0 - bbn[0], ntop - bbn[1]), s, font=NUM, fill=col)
    if pct5 is not None:
        d.text((x0 + nw + gap - bbp[0], ntop + nh - (bbp[3] - bbp[1]) - bbp[1]),
               "%", font=PCT, fill=col)
    # time-left (vector clock + text), centered on cy_time
    txt = left or ""
    bbt = d.textbbox((0, 0), txt, font=SEMI)
    tw, th = bbt[2] - bbt[0], bbt[3] - bbt[1]
    cr = big * 0.028
    start = cx - (tw + cr * 2 + big * 0.018) / 2
    lw = max(1, int(S * 0.9))
    ccx, ccy = start + cr, cy_time
    d.ellipse([ccx - cr, ccy - cr, ccx + cr, ccy + cr], outline=dim, width=lw)
    d.line([ccx, ccy, ccx, ccy - cr * 0.55], fill=dim, width=lw)
    d.line([ccx, ccy, ccx + cr * 0.5, ccy], fill=dim, width=lw)
    d.text((start + cr * 2 + big * 0.018 - bbt[0], cy_time - th / 2 - bbt[1]),
           txt, font=SEMI, fill=dim)
    # 7-day pct label, same color as the inner ring
    s7 = f"7D  {int(round(pct7))}%" if pct7 is not None else "7D  —"
    bb7 = d.textbbox((0, 0), s7, font=SM)
    d.text((cx - (bb7[2] - bb7[0]) / 2, cy_7d - (bb7[3] - bb7[1]) / 2 - bb7[1]),
           s7, font=SM, fill=col7)
    out = im.resize((D, D), Image.LANCZOS)
    regions = {"pin": (D * 0.5 - 0.20 * D, D * 0.285, D * 0.07),
               "close": (D * 0.5 + 0.20 * D, D * 0.285, D * 0.07),
               "chip": (D * 0.35, D * 0.115, D * 0.65, D * 0.24)}
    return out, regions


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
            "pct5": None, "left": "", "pct7": None, "regions": {}, "drag": None}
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
    status_dot.bind("<Button-1>", lambda e: (open_status_page(), "break"))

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
        b.bind("<Button-1>", lambda e: (cmd(), "break"))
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
            menu = pystray.Menu(
                pystray.MenuItem(tr("tray_show"),
                                 lambda icon, item: show_window(),
                                 default=True),
                pystray.MenuItem(tr("tray_exit"),
                                 lambda icon, item: quit_app()))
            ic = pystray.Icon("ClaudeUsageWidget", img, "Claude Usage Widget",
                              menu)
            tray["icon"] = ic
            ic.run_detached()
        except Exception:
            tray["icon"] = None

    root.bind("<Escape>", hide_to_tray)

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

    # ---------- mini desktop widget ----------
    def mini_diam():
        return max(int(110 * UI), int(WIDGET_BASE * mini["scale"] * UI))

    def mini_render():
        if not (mini["shown"] and mini["win"] and mini["win"].winfo_exists()):
            return
        D = mini_diam()
        sh = mini["status_hex"]
        sc = None
        if sh:
            try:
                sc = _rgba(sh)[:3]
            except Exception:
                sc = None
        try:        # a PIL/render failure must never kill the caller's loop
            img, regions = render_widget_face(
                D, mini["pct5"], mini["left"], mini["pct7"], sc,
                cfg.get("widget_pinned", True),
                int(cfg.get("widget_lo", 60)), int(cfg.get("widget_hi", 85)))
        except Exception:
            return
        mini["regions"] = regions
        try:
            _layered_blit(mini["win"].winfo_id(), img,
                          int(cfg.get("opacity", 0.96) * 255))
        except Exception:
            pass

    def mini_update(st):
        b = st.get("block") or {}
        wk = st.get("week") or {}
        mini["pct5"] = b.get("pct")
        ml = b.get("mins_left")
        mini["left"] = fmt_time_left(ml) if ml is not None else "—"
        mini["pct7"] = wk.get("pct")
        if mini["shown"]:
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
            w.bind("<MouseWheel>", mini_on_wheel)
            w.bind("<Escape>", lambda e: mini_hide())
        mini["shown"] = True
        cfg["widget_shown"] = True
        save_config(cfg)
        mini_update(last_stats["st"]) if last_stats["st"] else mini_render()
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
        win.bind("<Button-1>", lambda e: win.focus_force())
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
        x_btn.bind("<Button-1>", lambda e: (win.destroy(), "break"))

        body_s = tk.Frame(win, bg=BG_CARD)
        body_s.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        def section(txt):
            tk.Label(body_s, text=txt, bg=BG_CARD, fg=FG_DIM,
                     font=(FONT, 8, "bold")).pack(anchor="w",
                                                  padx=10, pady=(8, 0))

        def chk(label_txt, key, command=None):
            var = tk.BooleanVar(value=bool(cfg.get(key, True)))

            def on_change():
                cfg[key] = var.get()
                save_config(cfg)
                if command:
                    command(var.get())
            tk.Checkbutton(body_s, text=label_txt, variable=var,
                           command=on_change, bg=BG_CARD, fg=FG,
                           activebackground=BG_CARD, activeforeground=FG,
                           selectcolor=BG, font=(FONT, 9), anchor="w",
                           cursor="hand2", highlightthickness=0,
                           bd=0).pack(fill="x", padx=10)
            return var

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
        w_.bind("<Button-1>", lambda e: (copy_text(CMD_MONITOR, h1), "break"))

    r2, l2, h2 = tool_row("📋", tr("tool_statusline"))
    for w_ in (r2, l2, h2):
        w_.bind("<Button-1>", lambda e: (copy_text(CMD_STATUSLINE, h2), "break"))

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
        w_.bind("<Button-1>", lambda e: (toggle_ext(), "break"))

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

    def focus_terminal(s, lbl=None):
        """Double-click on a session name -> bring its terminal to the front.
        The window/process sweep runs on a worker thread so the click never
        stalls the UI; SetForegroundWindow still succeeds because our process
        is the foreground one at click time."""
        def work():
            hwnd = None
            try:
                hwnd = find_terminal_hwnd(s["file"])
            except Exception:
                hwnd = None
            if hwnd:
                try:
                    _bring_to_front(hwnd)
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

    # Anti-flicker: rows are created once and recycled. A refresh only calls
    # .config() on existing labels (no repaint storm); rows are packed /
    # unpacked ONLY when the session count actually changes, which is the
    # only time the window may legitimately change height.
    sess_rows = []
    sess_empty = {"lbl": None}

    def _make_sess_row():
        r_1 = tk.Frame(sess_container, bg=BG_CARD)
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
        row = {"r1": r_1, "r2": r_2, "name": name_lbl, "state": state_lbl,
               "tok": tok_lbl, "id": id_lbl, "model": model_lbl,
               "sess": None, "visible": False}
        name_lbl.bind("<Double-Button-1>",
                      lambda e: row["sess"] and focus_terminal(row["sess"],
                                                               name_lbl))
        id_lbl.bind("<Double-Button-1>",
                    lambda e: row["sess"] and copy_session_id(
                        row["sess"]["id"], id_lbl))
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
            name = s.get("display") or s["project"][:22]
            m = int(s["idle_min"])
            if s["status"] == "standby":
                state = tr("idle_m", m=m) if m < 60 else tr("idle_h", h=m // 60)
            elif s["status"] == "closed":
                state = (tr("closed_m", m=m) if m < 60
                         else tr("closed_h", h=m // 60))
            else:
                state = tr(ST_LABEL[s["status"]])
            row["name"].config(text=f"{dot} {name}", fg=col)
            row["state"].config(text=state, fg=col)
            row["tok"].config(text=f"{fmt_tok(s['tokens'])} tok · ")
            row["id"].config(text=tr("id_hint", id=s["id"][:18]))
            row["model"].config(text=s["models"])
            if not row["visible"]:
                # hidden rows are always a suffix of the pool, so re-packing
                # in index order keeps the visual order intact
                row["r1"].pack(fill="x", padx=10, pady=(3, 0))
                row["r2"].pack(fill="x", padx=10)
                row["visible"] = True

    # ---------- active ⇄ idle view + peon notifications ----------
    sess_state = {"mode": "active", "active": [], "idle": [], "prev": {}}
    usage_note = {"th": None}   # last notified usage threshold
    endwarn = {"reset_at": None, "fired": set()}   # window-end warnings

    def update_sessions_card():
        act, idl = sess_state["active"], sess_state["idle"]
        if sess_state["mode"] == "active":
            sess_hdr.config(text=tr("sess_card", n=len(act)))
            sess_toggle.config(text=tr("toggle_idle", n=len(idl)))
            render_sessions(act[:4])
        else:
            sess_hdr.config(text=tr("idle_card", n=len(idl)))
            sess_toggle.config(text=tr("toggle_active", n=len(act)))
            render_sessions(idl)

    def toggle_sessions():
        sess_state["mode"] = "idle" if sess_state["mode"] == "active" else "active"
        update_sessions_card()
    sess_toggle.bind("<Button-1>", lambda e: (toggle_sessions(), "break"))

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
            for s in sess_state["active"]:
                new = session_status(s["file"])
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
        for s_ in sess_state["active"]:
            # the worker's status snapshot can be seconds old by now; a stale
            # value would roll prev[] back and make the 5s poll re-fire the
            # SAME answered/needs-you toast. Re-read on the main thread (one
            # cheap 64KB tail per active session — same cost as one poll tick).
            fresh = session_status(s_["file"])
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
            for s in (st.get("sessions") or []) + (st.get("idle_sessions") or []):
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
