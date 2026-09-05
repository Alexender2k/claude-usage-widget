# Claude Usage Widget v4.3.0

The biggest update yet: a **90+ agent adversarial audit** of the entire
codebase (42 confirmed findings, every fix re-verified), a massive
performance overhaul, **Fable 5 usage tracking**, and a redesigned mini
gauge.

## ⬇️ Download & run
Grab **`ClaudeUsageWidget.exe`** below and run it — one self-contained
file, **no Python needed**. Windows 10/11. On first launch SmartScreen may
warn (unsigned exe): *More info → Run anyway*. Settings are created next
to the exe.

> Requires **Claude Code installed and logged in** on the same Windows
> account — the widget reads that user's local `~/.claude` data.

## 🆕 Fable 5 usage
- The 7-DAY card now shows a **per-model split row**. Fable is always
  visible, best data first:
  1. the **official weekly Fable bucket** from Anthropic's API (the same
     number claude.ai's usage page shows), colored by usage;
  2. otherwise a **local estimate** from your own transcripts
     ("Fable ≈N% of tokens · count");
  3. a plain "Fable usage: 0%" only when the API replied and no Fable
     usage exists anywhere; "Fable —" when there is no data at all.
- Opus/Sonnet weekly percentages appear alongside when reported.
- Fable/Mythos models now also feed the cost estimates.

## ⚡ Performance & responsiveness
- **No more UI freezes**: the whole stats pipeline (network fetch,
  transcript scan, process sweep) moved off the UI thread. Previously it
  froze the window 1.4–2 s on every refresh and up to 8 s+ offline; the
  window also appears instantly at startup now.
- **Incremental transcript parsing**: only bytes appended since the last
  tick are parsed instead of re-reading the entire history every 30 s —
  warm scan went from **~1400 ms to ~50 ms**, and stays flat as your
  history grows.

## 🎯 Mini gauge redesign
- **Two progress rings**: outer = 5-hour window, inner = 7-day window,
  both on the green→amber→red gradient driven by your ⚙ thresholds.
- **Pin and ✕ moved to the top**, flanking the space under the Claude
  chip; the percentage, time-left and 7D% sit lower with room to breathe.
- **Double-click** the gauge to raise the main window; **middle-click**
  to tuck it away into the tray.

## 🛡️ Stability (from the audit)
- Closing from the taskbar no longer leaves a zombie process with a dead
  tray icon.
- **Single-instance guard** — a second copy just raises the first one.
- Config writes are **atomic, debounced and validated** — a crash can no
  longer wipe your settings, and a hand-edited config can't crash the app.
- Windows restored **on-screen** even after a monitor was disconnected.
- A failed refresh can never kill the auto-refresh loop; a manual ⟳/F5
  during a running refresh is queued instead of silently dropped.
- No more duplicate "answer ready" toasts; toast stacking fixed; toasts
  appear on the app's monitor.
- GDI handle guards in the gauge renderer (no more potential access
  violations under resource pressure).

## ✨ Polish
- **DPI awareness** — crisp text and gauge at 125/150% display scaling.
- Theme fixes: the gauge follows F6 theme switches live and stays
  readable on the light *Daylight* theme.
- **Click a peon toast to jump straight to that terminal.**
- Localized day-of-week in all 6 languages (EN/FR/DE/IT/ES/RO).
- `--version` flag (small dialog from the exe); `--stats` now masks
  email/UUID/session IDs so its output is safe to share
  (`--stats-full` keeps them).

## 🔧 Build & supply chain
- `build_exe.bat` fixed end-to-end: works with the `py` launcher alone,
  installs all pinned dependencies, refuses to destroy a fresh build when
  the widget is still running, and warns up front if the exe is open.
- `ccusage` is **version-pinned** and spawned without a shell, with a
  full process-tree kill on timeout. `requirements.txt` fully pinned.
- Version embedded everywhere: exe Properties → Details, ⚙ Settings,
  `--version`.

## 🔒 Privacy (unchanged promise, sharper docs)
Open, unobfuscated Python. Your OAuth token is used only for the official
usage call to `api.anthropic.com`; session IDs never leave your machine.
Full egress list in the README. No telemetry.

---

**Full changelog:** `v4.2...v4.3.0` — 7 commits, including the audit-fix
mega-commit and the adversarially re-verified follow-ups.

☕ Enjoying the widget? **https://ko-fi.com/alexandrudraghici**

*Designed by Alexandru Drăghici · GNU GPL v3*
