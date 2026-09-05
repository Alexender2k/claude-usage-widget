# Claude Usage Widget v4.4.0

The terminal-wrangling update: a one-click **terminal grid** with an
optional ninja flight and overlay show, a full **/status panel** on hover,
session **identity colors**, a **RECENTLY CLOSED** view, live status from
Claude Code's own session registry — plus real 2026 model prices and an
instant cold start.

## ⬇️ Download & run
Grab **`ClaudeUsageWidget.exe`** below and run it — one self-contained
file, **no Python needed**. Windows 10/11. On first launch SmartScreen may
warn (unsigned exe): *More info → Run anyway*. Settings are created next
to the exe.

> Requires **Claude Code installed and logged in** on the same Windows
> account — the widget reads that user's local `~/.claude` data.

## 🧲 Terminal grid (ported from claudew)
- **▦ / F7 / tray submenu / your own system-wide hotkey / `--grid`**: snap
  every Claude Code terminal into a verified grid on any monitor
  (aspect-aware layout, exact placement re-measured per window).
- Optional **flight**: windows glide to their cells concurrently along
  randomized arcs (or straight); optional **overlay show** — vignette,
  light sweep, cells glowing in where the windows land, a drifting Claude
  asterisk that explodes; per-monitor-DPI-correct, click-through, 50%
  opacity cap. Both off by default.
- **F8** renames every session's terminal **tab** to its project folder
  (via console attach, so Windows Terminal tabs really change).

## 🗂 Sessions card, reworked
- Mouse model on every row: **click** copies the session id,
  **right-click** opens the project folder, **middle-click** raises the
  terminal maximized, **hover 2 s** opens a `/status`-style panel —
  version, remote session id, model · effort, permissions, login (plan +
  rate tier), memory files, MCP servers, settings (incl. managed), rate
  limits, per-session prompt-cache stats, estimated context left, last
  prompt.
- **F3** toggles row labels between session names and project folders;
  **F4** switches the dots to **identity colors** — the `/color` you set
  in that terminal (read from the transcript), with a persistent palette
  fallback.
- New **RECENTLY CLOSED** view (the ⇄ toggle cycles active → idle →
  closed): your interactive sessions of the last 7 days with the moment
  the widget saw them close, the project folder and the context left —
  agent/headless runs and deleted folders are filtered out.
- Liveness and busy/idle/shell status now come from Claude Code's own
  **session registry** (`~/.claude/sessions`), pid-recycling-safe, with
  the old heuristics as fallback: closed terminals disappear instantly and
  interrupted turns no longer show as "thinking".

## 🎛 Mini gauge
- **Right-click cycles the center**: 5-hour % → weekly **Fable** % → 7-day
  %, each with the right sub-lines; the rings always stay 5h/7d.
- Start with Windows checkbox; memoized rendering.

## ⚡ Accuracy & speed
- **Version-aware model prices** (Opus 4.5+ = $5/$25, Sonnet 5 = $2/$10,
  Fable = $10/$50): cost estimates were ~2× inflated before.
- **Persistent parse cache**: cold start and the `--grid`/`--stats` CLI
  drop from ~2 s of re-parsing to ~0.1 s.
- Hardening: API-reply throttle guard, UTF-8 ccusage, unified tail reader,
  subagent transcripts never mistaken for the session, config-editing
  focus fix, `CLAUDE_CONFIG_DIR` honored everywhere.

## 🔧 Source
Now three files that ship together (the exe bundles them):
`claude_usage_widget.pyw` (UI), `claude_usage_core.py` (data),
`claude_usage_win32.py` (Win32 plumbing).

## 🔒 Privacy (unchanged promise)
Open, unobfuscated Python. Your OAuth token is used only for the official
usage call to `api.anthropic.com`; session ids and transcripts never leave
your machine. Full egress list in the README. No telemetry.

---

**Full changelog:** `v4.3.0...v4.4.0`

☕ Enjoying the widget? **https://ko-fi.com/alexandrudraghici**

*Designed by Alexandru Drăghici · GNU GPL v3*
