# Upgrade progress

Plan: `FEATURE_GAP.md`. Reference clones: `~/nexus-reference` (never committed).

## Status

- [x] Studied Roamies, OpenJarvis, CapriCore, Uvi, Nod (README + source); licences checked
- [x] Wrote FEATURE_GAP.md and the Phase 2 decision
- [x] User approved (2026-12-31); WhatsApp via the official Cloud API + Cloudflare Tunnel instead of Telegram
- [x] Phase 1: features #9–14, #22–40 — committed, tests pass, live-tested (stopwatch, cards, commitments)
- [x] Phase 2: agent engine (#1–8) — nexus/agent/ (engine, schedule, skills), approval categories, Agent page; live-tested (create + verify a file)
- [x] Phase 3: Memory library + Memory page (nexus/memory/library.py, MemoryPage.qml); live-tested (add, answer with citation, delete)
- [x] Phase 4: NEXUS-MACOS pushed; GitHub Actions (macos-latest) all green: app builds (universal), unit tests, bundle checks, launch smoke test, installer dry run, and the full NEXUS suite on macOS. CI found real Mac bugs (LOCAL_PEERCRED peer check, /proc uses, sandbox profile, scipy), all fixed in NEXUS.
- [x] Phase 5 (first round): NEXUS, NEXUS-KDE, hyprland-ecosystem, NEXUS-MACOS pushed. hyprland-ecosystem templates/nexus-config.toml still has the user's uncommitted 2026-12-23 change (left alone).
- [x] Phone app (nexus/remote: server, devices, certs, web/ PWA), Phone page, nexus --pair/--setup-phone; live-tested on the real daemon (pair, chat, phone voice via Phonon 0.06 s, spoken reply, unpair) + headless-Chromium screenshots
- [x] Away mode (nexus/companion/away.py, away_mode tool, lock-screen line, battery budget); unit-tested, NOT live-tested (it locks and blanks the user's screen)
- [x] Offline mode (nexus/core/offline.py) enforced in registry, executor, router, TTS, runtime
- [x] Phonon 2.5 STT (PhononSTT + whisper fallback, nexus --setup-phonon); installed here, compared with whisper.cpp (equal accuracy on test phrases, faster, CPU)
- [ ] Tailscale on the laptop: needs the user (sudo pacman -S tailscale, tailscaled, tailscale up, set --operator), then nexus --setup-phone
- [ ] Push the phone app / Away / offline / Phonon round to NEXUS-KDE, hyprland-ecosystem, NEXUS-MACOS installers
- [ ] Then: iPhone app connected to the laptop's NEXUS

## Notes for resuming

- Commit as NEXUS (`git -c user.name=NEXUS -c user.email=nexus@localhost commit`), one feature per commit.
- Never commit secrets, memory uploads, or personal data (city, username, email, voice IDs).
- Test with `.venv/bin/python -m pytest -q`; tests are isolated from the real config and mpv.
