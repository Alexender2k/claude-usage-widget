# Claude Usage Widget (Windows)

<img width="402" height="675" alt="image" src="https://github.com/user-attachments/assets/dcbfc945-f3be-4f9e-87f9-1f071463a320" />

Floating desktop dashboard showing your Claude Code usage (Pro/Max plan).
Current version: **v4.4.0** — shown in ⚙ Settings and in the exe's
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
  the last 10 minutes (a terminal closed meanwhile moves to the RECENTLY
  CLOSED view): session name or project folder (**F3** toggles),
  tokens, model, session ID. Shows up to 4 rows; the header count is
  always the full total. **Click a row to copy its ID** ("copied ✓").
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

The source is three files that must stay together: `claude_usage_widget.pyw`
(Tk UI + entry point), `claude_usage_core.py` (config, languages, data
sources, transcript parsing, stats, session ↔ terminal mapping) and
`claude_usage_win32.py` (Win32 plumbing: windows, monitors, verified grid
moves, the layered mini-gauge window, autostart). The built exe bundles all
three.

**Build your own exe:** `pip install -r requirements.txt`, then double-click
`build_exe.bat` → `ClaudeUsageWidget.exe` (bundles Python + the icon; the
`.bat` must keep CRLF line endings — see Troubleshooting).

**Autostart:** tick **Start with Windows** in ⚙ Settings (it writes an
`HKCU\…\CurrentVersion\Run` entry for the exe/script you're running — untick
to remove it). The manual way still works: `Win+R` → `shell:startup` → drop a
shortcut to the exe there.

> Requires **Claude Code installed and logged in** on the same Windows
> account — the widget reads that user's local `~/.claude` data (never yours).

## Controls
Drag anywhere to move (position is saved) · ⚙ settings ·
⟳ refresh (also forces official re-fetch) · 📌 always-on-top ·
— minimize (to the taskbar; restore via its taskbar button or the tray) ·
✕ quit · ▦ grid all Claude terminals (see *Terminal grid*) · ☕ donate.
The footer shows a `⟳ Ns` countdown to the next automatic refresh, so you
can tell when a manual refresh is pointless.

**Keyboard** (after clicking the widget so it has focus):
- **F5** — refresh now (same as ⟳). A manual refresh **resets** the
  countdown (it restarts the interval from now).
- **F6** — cycle the color theme. Five themes ship: *Charcoal* (default),
  *High Contrast* (brighter, high-contrast gray text), *Midnight*, *Nord*,
  *Daylight* (light). The choice is saved and applied live to the whole UI.
- **F7** — snap every Claude Code terminal into a grid (same as ▦).
- **F3** — toggle what the session rows are labeled with: the session's
  **name** (the AI conversation title, as in the terminal title) or the
  **project folder**. Applies to active and idle rows; persisted.
- **F4** — toggle what the dot in front of a session shows: its **status**
  (default: blue thinking, red needs you, green answered, orange idle) or
  its **identity color** — the color you set with `/color` inside that
  terminal (red, blue, green, yellow, purple, orange, pink, cyan; Claude
  Code records it in the transcript, `/color default` clears it), or, for
  sessions without one, a distinct palette color assigned once and remembered in
  `claude_widget_state.json`, so it stays when the session goes idle and
  across restarts. Status stays visible in the text on the right.
  Persisted.
- **F8** — rename every live session's terminal **tab** (and window
  caption) to its **project folder** name (useful before screen-sharing or
  gridding). The tab itself is renamed by briefly attaching to that
  session's console and setting its title — ConPTY forwards it into the
  Windows Terminal tab. One shot: Claude Code takes each title back (its
  glyph + conversation name) whenever that session's state changes — press
  F8 again to reapply. Like all F-keys here, the widget must have focus
  (click it first).
- **Esc** — minimize to the tray.

## Mini-widget (desktop gauge)
<img width="146" height="146" alt="image" src="https://github.com/user-attachments/assets/ce1362d8-de8c-4af2-abdb-3ca518aeb20e" />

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
- **Right-click** cycles what the CENTER shows: **5-hour %** (clock +
  time to reset, "7D n%" underneath) → **Fable** weekly % (the 5-hour
  clock stays in the middle, "Fable" underneath) → **7-day %** (clock +
  time to the weekly reset, "5H n%" underneath) → back. The two rings
  always stay 5-hour (outer) / 7-day (inner); persisted.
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
**Start with Windows**, toast notifications on/off, notification sound,
usage alerts, window-end warnings (a toast 30/15/5 min before the 5-hour
window resets, including the current usage %), Claude status indicator
on/off, refresh interval (30/60/120/180/300 s), language (6, applies after
restart), and the **Terminal grid** target (monitor, columns, gap — see
below). Opacity applies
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
right-click → **Grid terminals ▸** snaps every Claude Code terminal into a
grid (default target, or any monitor listed); right-click → "Exit" to quit.

## Sessions card
- Session names are colored by status: **blue** thinking, **red** waiting
  for your approval (a tool call pending > 60 s — usually a permission
  prompt), **green** answered, **orange** idle/stand-by or running a shell
  command. Liveness and busy/idle come from Claude Code's own **session
  registry** (`~/.claude/sessions/<pid>.json`, verified against the live
  process) whenever it exists, with the window-title / transcript
  heuristics as the fallback — so an interrupted turn no longer shows as
  "thinking" and a closed terminal drops out immediately.
- Mouse model on a session row (either line, active and idle rows alike):
  - **click** (no drag) → copies the session ID ("copied ✓"); dragging the
    widget from a row still just moves it;
  - **right-click** → opens the project folder in Explorer;
  - **middle-click** → brings the session's terminal window to the front
    **maximized** (matched by the window title Claude Code sets, with a
    process-tree fallback; works while the terminal is open);
  - **hover for 2 s** → the `/status` info panel below; it stays while the
    pointer is on the row or on the panel and closes when you leave (or
    on click / Esc / after 25 s).
- **The `/status` panel** shows what `/status` shows inside
  that terminal, read from its transcript and the local config files:
  Claude Code version and entry point, the full session ID, the Remote
  Control session id when one is linked, the full working directory, git
  branch, model · effort (· fast), permission mode, login (plan and rate
  tier, e.g. *Claude Max 20x*, email, organization/role), memory files in
  play (`CLAUDE.md`, `CLAUDE.local.md`, `.claude/CLAUDE.md`, `~/.claude/CLAUDE.md`),
  MCP servers (project, global, `.mcp.json`), settings files in play
  (including managed settings), the terminal window's title, the official
  rate limits (5h / 7d), the session's prompt-cache metrics (hit ratio,
  tokens re-cached, uncached input), start → last activity, replies ·
  tokens · estimated cost (· lines added/removed when known), current
  status and the last prompt.
- The **⇄ toggle** on the card header cycles through three views:
  **ACTIVE** (alive, wrote in the last 10 min), **IDLE** (alive stand-by,
  last 24 h, orange) and **RECENTLY CLOSED** (last 7 days). A closed row
  shows the session name (or folder — F3), the project folder, when it was
  closed (✕ HH:MM — the moment the widget saw the terminal disappear,
  falling back to the transcript's last write for closes it wasn't running
  to see) and the estimated **% of context still free** when it closed.
  Only YOUR terminals are listed: interactive sessions whose project
  folder still exists on disk (headless / agent-spawned runs — entrypoint
  `sdk-cli` — and sessions of deleted folders are skipped)
  (from the last request's token usage vs the model's context window).
  Liveness comes from Claude Code's session registry, so a just-closed
  terminal moves there on the next refresh.
- Peon-style toasts pop up bottom-right (with a sound) when a working
  terminal delivers its answer or gets blocked waiting for approval —
  **click the toast to jump straight to that terminal**. Disable via
  `"notifications": false` / `"notify_sound": false` in
  `claude_widget_config.json`.
- Usage toasts: one at every 5% of the 5-hour window consumed, and at
  every 1% once usage passes 90% (granularity bounded by the official
  API's 5-minute refresh).

## Terminal grid (▦ / F7)
When the terminal count gets out of hand, **▦** (next to ◔), **F7**, or the
tray's **Grid terminals ▸** submenu snaps every Claude Code terminal window
into a grid on one monitor — an instant overview of all your sessions.
- **Which windows**: visible terminal windows (Windows Terminal, conhost,
  Alacritty, WezTerm, mintty, Tabby, Hyper, …) whose title starts with a
  Claude Code busy glyph (· ✢ ✳ ✶ ✺ ✻ ✽ ◐ ◑ ◒ ◓) or contains "claude", **plus** the
  terminals of the sessions the widget already tracks — so an idle session
  whose title is a plain task name is gridded too. Editors (VS Code,
  Cursor), browsers and windows on other virtual desktops are never moved.
- **Where**: ⚙ → *Terminal grid* → monitor (default: the widget's own
  monitor; monitors are numbered left-to-right), columns (0 = auto: an
  aspect-aware layout that keeps cells close to a wide terminal shape and
  also works on portrait monitors), gap in px. The tray submenu offers
  every monitor directly.
- **The flight** (⚙ → *Terminal grid* → *Flight*; default **instant**, the
  behavior of previous versions): windows can *glide* to their cells
  concurrently instead of teleporting — **straight**, or along their own
  randomized curved **arc** (the claudew "ninja flight": random stagger and
  speed, easeInOutCubic, position-only moves at ~100 fps so there's no
  terminal reflow mid-flight; each window is resized once up front, and
  windows already in their cell don't twitch). The verified-placement pass
  always runs afterwards — the choreography never costs correctness.
  CLI: `--glide off|line|arc`.
- **Global shortcut** (⚙ → *Terminal grid* → *Global shortcut*): type a
  combo like `ctrl+alt+g` (modifiers `ctrl`/`alt`/`shift`/`win` + a letter,
  digit or F-key) and gridding works **from anywhere** — a terminal, the
  desktop — no need to focus the widget first. Registered system-wide via
  `RegisterHotKey`; the status next to the field shows *active ✓* or
  *invalid / already in use* (another app may own the combo). Empty = off
  (the default). F7 keeps working when the widget has focus.
- **The show** (checkbox *Overlay show*, off by default; CLI `--fx` /
  `--no-fx`): a ~6 s claudew overlay on the target monitor while the
  windows fly, **capped at 50% opacity** (visible but not in the way) — dark
  vignette, a light sweep, the grid cells glowing in exactly where each
  terminal lands, and a big spinning ✳ in Claude orange that drifts around
  the monitor on a randomized path (a new curve every run) before
  **exploding** into a shower of spinning orange pieces with gravity and
  burnout; the rest slips away quietly. Click-through, steals no focus; any
  click **inside that monitor** kills the show instantly (a low-level mouse
  hook catches even the fastest click — the click still goes to whatever
  you clicked; other monitors leave it playing). It runs as a separate
  throwaway PowerShell process (written to `%TEMP%\claude-widget-fx.ps1`);
  if it ever errors it just logs to `%TEMP%\claude-widget-fx.log` — the
  snap itself is never affected.
- **Verified placement**: minimized windows are restored and waited on,
  then each window is moved by its *visible* frame and re-measured
  (retrying with fresh frame margins) until it actually sits in its cell.
  The toast and footer say `N terminals · C×R grid · monitor M` — or name
  exactly which window failed. Windows keep their cell across repeated
  runs instead of reshuffling when a title changes.
- **Scriptable**: `ClaudeUsageWidget.exe --grid [--monitor N] [--dry-run]`
  (`python claude_usage_widget.pyw --grid …` from source) prints the plan
  and exits 1 on any failure; `--dry-run` moves nothing.
- Limitation: Windows can only move whole windows, not tabs — several
  sessions as tabs of one Windows Terminal window count as one window
  (open one window per session, e.g. `wt -w new`, to grid them separately).

## Files
Everything the widget writes lives next to the script/exe (no tokens or
session content, ever):
- `claude_widget_config.json` — position, language, opacity, always-on-top,
  theme, taskbar visibility, notification/refresh/status settings, the
  mini-widget state (shown, position, size, pin, thresholds) and the
  terminal-grid target (`grid_monitor`, `grid_cols`, `grid_gap`).
- `claude_widget_state.json` — the last seen 5-hour window (percentage +
  reset time), so the card keeps counting down when no terminal is active,
  plus observed session close times and the assigned identity colors.
- `claude_widget_cache.pkl` — the incremental transcript-parse cache
  (per-file offsets and parsed usage entries), so a fresh start or a
  `--grid` / `--stats` run is instant instead of re-parsing hundreds of MB
  of history; safe to delete (it just rebuilds).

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
The widget is open Python (three source files) packaged with PyInstaller —
the `.exe` is not obfuscated, so you can verify all of the below yourself
rather than taking it on trust. No API keys are embedded in the build.

**Local files it reads** (besides the transcripts): `~/.claude.json`
(account, MCP servers, per-project stats), `~/.claude/settings.json`,
`~/.claude/sessions/*.json` (the live session registry: pid, status, name;
the messaging socket path in there is never used).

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
