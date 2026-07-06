# Claude Usage Widget (Windows)

<img width="370" height="655" alt="image" src="https://github.com/user-attachments/assets/728f44d8-f6d8-4e21-b2f3-cc95956dbd91" />

Floating desktop dashboard showing your Claude Code usage (Pro/Max plan).
Current version: **v4.3.0** — shown in ⚙ Settings and in the exe's
Properties → Details; `ClaudeUsageWidget.exe --version` pops a small dialog
(`python claude_usage_widget.pyw --version` prints to the console).
DPI-aware (crisp at 125/150% display scaling) and single-instance.

## Language
Six languages: **English, Français, Deutsch, Italiano, Español, Română**.
Pick one in ⚙ Settings → Language (applies after restart), or set
`"language"` in `claude_widget_config.json` to `en` / `fr` / `de` / `it` /
`es` / `ro`. The config is created automatically **next to the script/exe**;
if that folder is read-only (e.g. Program Files) it falls back to
`%USERPROFILE%\.claude_widget_config.json`.

## Support
If you find this useful, you can support development with a coffee:
**https://ko-fi.com/alexandrudraghici** — the **☕** button in the header
(and the donate button in ⚙ Settings) opens it.

## What it shows
- **ACCOUNT** — email, organization/role, end of account UUID (read from
  `~/.claude.json`), so you know the numbers are yours. Tokens are never shown.
- **5-HOUR WINDOW** — the official Anthropic percentage for YOUR account
  (same endpoint as `/usage`), reset time, time left, plus local tokens and
  burn rate. Card title shows the source: "OFFICIAL ANTHROPIC ✓",
  "OFFICIAL ANTHROPIC ✓ · last known" (counting down from the last saved
  window when the API can't be reached) or "local estimate (reason)". Official data is fetched at most every 5 min
  (Anthropic rate-limits this endpoint).
- **7-DAY WINDOW** — official weekly percentage + reset, local tokens, cost,
  plus a per-model split row. **Fable** is always shown, best data first:
  the official API bucket when reported (colored like the other usage
  percentages), otherwise a **local estimate** from your transcripts over the last
  7 days ("Fable ≈N% of tokens · <count>"; the token count is dropped when
  Opus/Sonnet share the row), a plain "Fable usage: 0%" only when the
  API replied and no Fable usage exists anywhere, and "Fable —" when there
  is no data at all. Opus/Sonnet percentages appear when reported.
- **ACTIVE SESSIONS (TERMINAL)** — every **live** terminal that wrote in
  the last 10 minutes (a terminal closed meanwhile drops to the idle list
  as gray "closed"): project, tokens, model, session ID. Shows up to
  4 rows; the header count is always the full total.
  **Double-click the ID to copy it** ("copied ✓").
- **STATISTICS** — today / all-time totals with estimated USD equivalent.
- **TOOLS** — click a row to copy its command to the clipboard. The widget
  **detects at startup** (and on every refresh) whether each tool is ready:
  - *Live monitor in terminal* → `pip install claude-monitor && claude-monitor`
    — shows "installed ✓" when the `claude-monitor` command exists.
    Note: `&&` works in cmd and PowerShell 7+; in old PowerShell 5 run the
    two commands separately. The monitor runs in its OWN terminal window.
  - *Statusline in Claude Code* → `npx -y ccstatusline@latest` — shows
    "configured ✓" when a statusline is set in `~/.claude/settings.json`.
    One-time interactive setup; afterwards Claude Code runs it automatically.
  - *Extended view (7 days)* → click to expand an in-widget ccusage panel:
    per-day bars, tokens and cost + total. Needs Node.js (shows "Node ✓" /
    "Node.js missing"). First open downloads the package (~30-60s), then
    results are cached for 10 minutes.

## Install / run
**Option A — prebuilt exe (no Python needed):** download
`ClaudeUsageWidget.exe` from the [Releases](../../releases) page and run it.
One self-contained file; nothing else to copy. Windows 10/11. On first run
SmartScreen may warn (unsigned exe) → *More info* → *Run anyway*.

**Option B — from source:**
1. Install Python 3.10+ from python.org ("Add Python to PATH").
2. `pip install -r requirements.txt`
3. Double-click `claude_usage_widget.pyw` (no console window), or run
   `pythonw claude_usage_widget.pyw`.

**Build your own exe:** `pip install -r requirements.txt`, then double-click
`build_exe.bat` → `ClaudeUsageWidget.exe` (bundles Python + the icon; the
`.bat` must keep CRLF line endings — see Troubleshooting).

**Autostart:** `Win+R` → `shell:startup` → drop a shortcut to the exe there.

> Requires **Claude Code installed and logged in** on the same Windows
> account — the widget reads that user's local `~/.claude` data (never yours).

## Controls
Drag anywhere to move (position is saved) · ⚙ settings ·
⟳ refresh (also forces official re-fetch) · 📌 always-on-top ·
— minimize (to the taskbar; restore via its taskbar button or the tray) ·
✕ quit · ☕ donate.
The footer shows a `⟳ Ns` countdown to the next automatic refresh, so you
can tell when a manual refresh is pointless.

**Keyboard** (after clicking the widget so it has focus):
- **F5** — refresh now (same as ⟳). A manual refresh **resets** the
  countdown (it restarts the interval from now).
- **F6** — cycle the color theme. Five themes ship: *Charcoal* (default),
  *High Contrast* (brighter, high-contrast gray text), *Midnight*, *Nord*,
  *Daylight* (light). The choice is saved and applied live to the whole UI.
- **Esc** — minimize to the tray.

## Mini-widget (desktop gauge)
<img width="117" height="117" alt="image" src="https://github.com/user-attachments/assets/4196817f-adc4-4a46-b2ba-ebfc032a6578" />

A small round always-on-top gauge, summonable from the **◔** button next to
⚙ (or the "Show mini-widget" toggle in settings). It shows the 5-hour
window % big in the center (colored green→amber→red by your thresholds),
two progress rings, the time left until reset, the 7-day %, and a "Claude"
status chip whose dot reflects service health (click it to open the status
page). It is its own window, so closing it leaves the main widget running.
- Two progress rings: the **outer ring is the 5-hour window**, the **inner
  ring is the 7-day window**, each colored with the same green→amber→red
  gradient as the center percentage, driven by your ⚙ Widget thresholds.
- **Drag** anywhere to move; it stays exactly where you drop it (persisted).
- **Double-click** brings the main window to the front;
  **middle-click** tucks the main window away into the tray.
- **Ctrl + mouse-wheel** resizes it (0.7×–1.4×, persisted).
- The **pin** (upper-left, under the chip) toggles always-on-top (its color
  reflects the state); the **×** (upper-right, or **Esc** after clicking the
  gauge) hides it — the main app stays up.
- Thresholds (green-below / red-above) live in the ⚙ Widget section;
  everything (size, position, pin, thresholds, shown/hidden) is persisted
  and restored. Rendered with antialiased per-pixel alpha (a layered
  window), so the round edge is smooth over any desktop.

<img width="297" height="540" alt="image" src="https://github.com/user-attachments/assets/c7187c84-89ae-48b5-93f8-dc0d742d81b8" />

**Settings (⚙)**: opacity (live slider), always-on-top, show in taskbar,
toast notifications on/off, notification sound, usage alerts, window-end
warnings (a toast 30/15/5 min before the 5-hour window resets, including
the current usage %), Claude status indicator on/off, refresh interval
(30/60/120/180/300 s), language (6, applies after restart). Opacity applies
to both the main window and the mini-widget. All saved to
`claude_widget_config.json` immediately. Drag the settings window by its
title bar.

**Claude status dot** (next to the title): live health of Claude Code
from `status.claude.com`, polled once a minute. Color = worst of the
**Claude Code** and **Claude API (api.anthropic.com)** component states:
🟢 operational · 🟡 degraded/maintenance · 🟠 partial outage · 🔴 major
outage · gray = unknown/offline. Component state is the authoritative
signal — an incident name is shown (in the tooltip) only when one of those
components is actually degraded, so model-access/policy banners that leave
everything operational (e.g. the Mythos/Fable suspension) stay green.
Incidents on other services (e.g. claude.ai) are ignored. Hover for the
status; click to open the status page.

**Tray**: the widget always has a system-tray icon. Press **ESC** (after
clicking the widget) to minimize it to the tray — monitoring, status
polling and all toasts keep running in the background. Left-click the
tray icon (or right-click → "Show widget") to bring it back;
right-click → "Exit" to quit.

## Sessions card
- Session names are colored by status: **blue** thinking, **red** waiting
  for your approval (a tool call pending > 60 s — usually a permission
  prompt), **green** answered, **orange** idle/stand-by.
- **Double-click a session name** to bring its terminal window to the
  front (matched by the window title Claude Code sets, with a process-tree
  fallback; works for active and idle sessions while the terminal is open).
- Double-click the session **id** to copy it.
- The **⇄ toggle** on the card header switches between ACTIVE sessions
  (wrote in the last 10 min) and IDLE sessions (last 24 h). Idle rows show
  the terminal's title (or its folder name) and come in two flavors:
  **orange** = the terminal/claude process still exists, **gray "closed"**
  = history only (terminal closed, headless/SDK run, or an old session id
  left behind by /clear) — double-click can't raise those.
- Peon-style toasts pop up bottom-right (with a sound) when a working
  terminal delivers its answer or gets blocked waiting for approval —
  **click the toast to jump straight to that terminal**. Disable via
  `"notifications": false` / `"notify_sound": false` in
  `claude_widget_config.json`.
- Usage toasts: one at every 5% of the 5-hour window consumed, and at
  every 1% once usage passes 90% (granularity bounded by the official
  API's 5-minute refresh).

## Files
Everything the widget writes lives next to the script/exe (no tokens or
session content, ever):
- `claude_widget_config.json` — position, language, opacity, always-on-top,
  theme, taskbar visibility, notification/refresh/status settings, and the
  mini-widget state (shown, position, size, pin, thresholds).
- `claude_widget_state.json` — the last seen 5-hour window (percentage +
  reset time), so the card keeps counting down when no terminal is active.

## Troubleshooting
- "token expired — open Claude Code once": start `claude` in a terminal
  (the CLI refreshes its own token), then press ⟳.
- "API rate-limited": normal if you press ⟳ repeatedly; recovers by itself.
- "not logged in": run `/login` in Claude Code.
- Console test: `python claude_usage_widget.pyw --stats` (identifiers are
  masked so the output is safe to share; `--stats-full` keeps them).
- **`build_exe.bat` runs but produces no `dist` folder and no .exe**: the
  `.bat` must have **Windows (CRLF)** line endings. If it was saved with
  Unix (LF) endings, `cmd.exe` mis-parses the multi-line PyInstaller command
  (the `^` line continuations), so the build silently produces nothing.
  Note: a missing `dist` folder is normal on success — the script moves the
  exe out and deletes `build`/`dist`; the real symptom is no
  `ClaudeUsageWidget.exe` appearing. Fix: re-save the file as CRLF (in
  VS Code, click "LF" in the bottom-right status bar and switch to "CRLF").

## Privacy
The widget is open Python packaged with PyInstaller — the `.exe` is not
obfuscated, so you can verify all of the below yourself rather than taking
it on trust. No API keys are embedded in the build.

**Sensitive data it touches**
- **OAuth token** (`~/.claude/.credentials.json`): read into memory only,
  used solely for the official usage call to `api.anthropic.com`. Never
  written, logged, or sent anywhere else.
- **Session IDs** (from the local `*.jsonl` files): only shown truncated
  and copied on demand. Never transmitted — they stay entirely on your
  machine.

**Everything that leaves your machine (complete list)**
1. `api.anthropic.com/api/oauth/usage` — with your token, for the usage
   percentages (same endpoint as `/usage`).
2. `status.claude.com/api/v2/summary.json` — no authentication, **no
   personal data**, just the public service status.
3. `npx ccusage@<pinned version>` — only if you open the extended panel.
   npm downloads the (version-pinned) ccusage package from
   registry.npmjs.org and runs it locally; it reads the same local
   transcripts, no token involved.

No telemetry, no analytics, no third-party servers. Tokens and session
content are never displayed or transmitted.

## Icon & taskbar (v4.1)
- `claude_usage_widget.ico` — original gauge-style icon (multi-size,
  16→256 px). Keep it next to the script; `build_exe.bat` embeds it
  automatically into `ClaudeUsageWidget.exe` (file icon, taskbar, Alt+Tab).
- Borderless windows are normally hidden from the Windows taskbar; the
  widget explicitly enables its taskbar button (and registers its own app
  identity so the taskbar shows the gauge icon, not the Python one).
  To hide it from the taskbar, set `"show_in_taskbar": false` in
  `claude_widget_config.json`.

## License
GNU GPL v3 — see [LICENSE](LICENSE). © 2026 Alexandru Drăghici.
