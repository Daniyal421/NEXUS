# Changelog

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
