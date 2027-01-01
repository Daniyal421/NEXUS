# Changelog

## 2027-01 (latest) — The HUD

- **Songs play without Zen.** `play_song`, `queue_song` and `music` were only offered when the Zen browser
  was installed, even though songs play through mpv. Without it (every Mac), "play Starboy" went to the
  model, which said it was playing or searched your files. "Next is play …" (a mishearing of "Nexus, play …")
  works too.
- **A fullscreen HUD replaces the sidebar.** SUPER+A (or clicking the capsule) brings up a holographic
  overlay in your wallpaper's colours: an animated core in the middle that reacts to NEXUS's voice
  and yours, live system gauges (CPU, GPU, RAM, battery, temperature, network), the conversation,
  timers, a voice oscilloscope, and agents / memory / phone / commands / status / settings on the
  right. Esc closes it.
- **New type**: Iosevka throughout the shell when it's installed (`ttc-iosevka`), otherwise the
  bundled Inter (`nexus/ui/shell/fonts/`, SIL Open Font License). A real scale: a big light clock,
  a bold status line, medium-weight labels, larger chat text with more line spacing.
- **A neural orb** at the centre: a sphere of glowing grains with a faint web of filaments and a
  hot core, drawn by a GPU shader in your accent colour. It drifts when idle, churns while
  thinking and swells with the voice. (The look was inspired by OpenUltron's orb; the shader is
  our own.)
- `nexus --away` now only accepts `on` or `off` (anything else used to turn Away mode off).
- **Liquid glass**: the HUD frosts your wallpaper and its panels are real glass over it (they
  refract what's behind, with a soft shadow, a top sheen and a bright edge). System stats are ring
  gauges, the core is a glass orb inside concentric rings that ripple with the voice, buttons are
  glass circles. Sentence-case Noto Sans with tabular figures throughout. The blur is drawn once
  and reused, so only the core animates.
- **The wake word opens it too**, see-through: clicks pass to whatever is underneath, the keyboard
  stays where it was, and it fades a few seconds after the reply. If something needs your approval,
  only the approval card takes clicks.
- **Start-up sequence** when NEXUS comes online (the rings draw in while the systems report), and
  **short sound effects** on open, listen, done and error. All three switch off in Settings → HUD
  (`[ui] hud_on_wake / hud_boot / hud_sounds`).
- Cheap to run: system numbers are read only while the HUD is open, a sleeping NVIDIA GPU is never
  woken to ask it, and the HUD costs nothing when closed (about 8% of one core while open on a 144 Hz
  screen).
- The art, sounds and layout are original: no film or game artwork, voices or logos.
- **`nexus --selftest`** checks the NEXUS that's running, end to end: a typed request, then a spoken
  one. A phrase made with the local voice goes through the real speech-to-text, request and spoken
  reply (you'll hear it). The cloud voice is never used to make the test phrase. `--no-voice` skips
  the spoken part.
- **The Away screen stays up**: it used to blank 30 s after the last key press, which looked like it
  had vanished. Now the screen stays on with the backlight at 15 % and your brightness comes back when
  you return. `[away] screen = "off"` brings back the blank screen.
- **Recovers from tool mistakes**: a file that isn't there now comes back with near matches or the
  folder's recent files, so a guessed name gets corrected rather than guessed again (every failed
  `read_file` in the audit log was an invented name). A call that already failed the same way
  isn't run again; it's told to change course. Timeouts can still retry.
- **No more orphaned speech servers**: Phonon, whisper.cpp and the mic watcher now stop with NEXUS
  even when it crashes or is killed (one had been left running since an earlier forced restart).

## 2027-01 — Rename it, Pomodoro, homelab skill, Away screen fixes Rename it, Pomodoro, homelab skill, Away screen fixes

- **Rename it**: "call yourself Friday" (or `nexus --rename Friday --also Fri,Jay`) changes what it
  calls itself, the wake word (plus common mishearings, e.g. Jarvis → jervis, jarvi), and the name in
  the sidebar, the phone app and Discord, live and saved. "also answer to Jay" / "stop answering to
  Jay" manage extra names. The program, folders and repos stay `nexus`.
- **Away screen fix**: Hyprland never switched a screen that NEXUS turned off back on, so Away mode
  could leave a black screen until the power button was pressed. NEXUS now turns on "any key wakes
  the screen" while away (restored afterwards). The Away screen stays visible until 30 s without
  input, then the screen goes off. A new **Right now** section shows agent goals, background jobs,
  timers and what's playing.
- **WhatsApp setup in one command**: `nexus --setup-whatsapp` asks for the token and app secret
  (hidden) and finds the app, WhatsApp account and number from the token. NEXUS now also links your
  WhatsApp account to the app on start (`whatsapp.business_account_id`); without that link, Meta
  doesn't deliver messages. The guide covers Meta's new use-case dashboard.
- **Pomodoro**: "start a pomodoro" runs rounds of focus (Do Not Disturb on) with 5-minute breaks and
  a 15-minute break every 4th round, announcing each change. Custom lengths ("pomodoro 50/10, 3
  rounds"), "skip the break", "how's my pomodoro", "stop the pomodoro". Survives a restart.
- **Homelab skill**: "how's the homelab", "homelab addresses", "Jellyfin logs", "restart Pi-hole",
  "update Immich" for a Docker compose homelab in `[homelab] dir` (default `~/homelab`). Reading
  runs freely; restart and update always ask first.

## 2027-01 — Sidebar redesign, lighter Away mode, less memory

- **Sidebar redesign**: glass modules in the wallpaper's colours, four labelled tabs (Chat, Agents,
  Memory, Phone) with Settings, Status and Commands behind the gear, a live strip for what NEXUS is
  doing, accent-tinted chat bubbles, tool steps as chips, a greeting with suggestions.
- **Away screen** (Hyprland): its own lock screen while away, with your normal one untouched. It shows
  the dimmed wallpaper, an accent orb, "Away", the time and a status line (battery and watts,
  agents, phone, time away). It costs almost nothing: no blur or animations, 30 s refresh, one
  small status file. Falls back to the normal lock screen if it can't start. `[away] styled_lock`.
- Away mode also quits NEXUS's own background browser (never your everyday Zen, never while an
  agent works or music plays); it reopens on the next request. `[away] close_browser`.
- Memory: the Kokoro voice was loaded twice (~470 MB each); one copy is now shared. Phonon's server
  restarts itself when idle once it grows past 1.3 GB.
- Tools are offered in a fixed order (the always-offered ones first), so consecutive prompts share
  more of their start.

## 2027-01 (later) — Phone app, Away mode, offline mode, Phonon

### Phone app
- NEXUS serves a Home Screen web app for the iPhone (no App Store, Mac or Apple account): chat,
  hold-to-talk voice (recognised on the laptop, spoken replies), approvals, agents, Memory uploads
  (photos, PDFs, documents), battery and Away mode. The colours follow the wallpaper.
- Over Tailscale (`tailscale serve`, your tailnet only) or a LAN with NEXUS's own CA (offline).
- One-time QR pairing; per-device tokens stored as hashes; lockout after repeated failures;
  Host/Origin checks; a fixed list of phone commands; per-device approval switch; audited.
- `nexus --setup-phone [--lan ADDRESS]`, `nexus --pair`; Sidebar → Phone page.

### Away mode
- Minimum power while NEXUS and agents keep running: power-saver profile, keyboard light off, screen
  locked and off, mic and GPU speech server off, model unloaded between requests, sleep (and lid-close
  sleep) inhibited. Battery budget pauses agents below `away.min_battery`. Shown on the lock screen
  line. Unlock to restore everything. “I'm heading out”, `nexus --away on|off`, the Phone page or the app.

### Offline mode
- `[general] offline = true`: internet tools aren't offered or run, cloud models are refused,
  ElevenLabs falls back to the local voice, WhatsApp and update checks don't start, Hugging Face
  downloads are off.

### Speech recognition
- Phonon 2.5 by Fermion Research (`nexus --setup-phonon`): offline, CPU, hotwords from learned names,
  whisper.cpp as automatic fallback (`[voice.stt] engine = "auto" | "phonon" | "whisper"`).

### macOS fixes (found by running the suite on a real Mac in CI)
- Socket peer check with `LOCAL_PEERCRED` (the Mac app couldn't connect before), process watching and
  the lock-screen check without `/proc`, a working Python sandbox profile, `scipy` declared.

## 2027-01 — Agents, Memory library, and more

### Agent mode
- Give NEXUS a goal (Agent page, or “work on this in the background: …”). It plans, works through the
  steps with its tools while you carry on, retries a failed step, revises the plan when needed and
  reports back. Live plan, action log, pause / resume / stop; runs are saved.
- **Approval categories**: deleting files, sending messages, spending money, installing software,
  entering passwords, changing system settings, privileged commands, firewall, users and disks always
  ask first, whatever the auto-approve level or a routine's pre-approval (`security.always_ask`).
- **Scheduled goals** (once, daily, weekdays, weekly, hourly). Only you can create them, and creating
  one asks first; agents can't create schedules, routines or reminders.
- **Skills**: save a successful run as a `SKILL.md`, run it again, or import a SKILL.md (you see it
  first; only its text is used, bundled scripts are never run).

### Memory library
- Memory page: drop or pick PDF, DOCX, TXT, MD, CSV, XLSX and images, or type a note. Everything is
  stored and indexed on your computer (OCR and image descriptions included).
- Answers use only the passages that match and list which items were used; the cloud notice names
  them. View, search, rename, tag, switch off and delete (deleting removes the index too). Remembered
  facts can be searched, pinned and deleted.

### Assistant
- Optional cloud models with your own key and a monthly spending limit, with a notice each time
  something is sent (`[ai.cloud.<name>]`). “Think hard about …” uses reasoning mode.
- MCP servers you configure and trust become tools.
- Text from web pages, files, the screen and messages is treated as data, never as instructions;
  after reading such text, anything that sends data out asks first.
- Answer cards (tables, comparisons, quizzes, checklists) in the panel.
- Diff review: file edits show a coloured diff in the approval card.
- Python sandbox (`run_python`, bubblewrap, no network).
- WhatsApp bot (official Cloud API, owner-only, voice notes, approvals stay on the PC). See
  `docs/WHATSAPP.md`.
- Pointing (“where's the … button?”), screen-watch sessions, area capture.
- Timers: pause / resume / snooze, stopwatch. “Say that again”. RSS headlines in the briefing.
- Web search: Wikipedia engine, site filters, include/exclude domains.
- Quiet in chosen apps; “why are you quiet?”. Offers a reminder when you say you'll do something.
- Voice effects (radio, reverb, helmet…), a call microphone (you + NEXUS as one input).
- Chess analysis (Stockfish, not for live games), instant replay clips (gpu-screen-recorder),
  Discord presence (off by default), daily update check.

### Fixes
- `~` works in terminal commands; `write_code` no longer writes code into plain-text files.
- Commands: “table” no longer triggers browser-tab tools.
- NEXUS no longer claims to have arranged things a tool didn't do.
