# Upgrade progress

Plan: `FEATURE_GAP.md`. Reference clones: `~/nexus-reference` (never committed).

## Status

- [x] Studied Roamies, OpenJarvis, CapriCore, Uvi, Nod (README + source); licences checked
- [x] Wrote FEATURE_GAP.md and the Phase 2 decision
- [x] User approved (2026-12-31); WhatsApp via the official Cloud API + Cloudflare Tunnel instead of Telegram
- [x] Phase 1: features #9–14, #22–40 — committed, tests pass, live-tested (stopwatch, cards, commitments)
- [x] Phase 2: agent engine (#1–8) — nexus/agent/ (engine, schedule, skills), approval categories, Agent page; live-tested (create + verify a file)
- [x] Phase 3: Memory library + Memory page (nexus/memory/library.py, MemoryPage.qml); live-tested (add, answer with citation, delete)
- [~] Phase 4: NEXUS-MACOS — core macOS backend pushed; ~/NEXUS-MACOS committed (6 commits), GitHub repo created but EMPTY: push blocked until gh has the `workflow` scope (gh auth refresh -h github.com -s workflow). Then push, watch Actions, fix compile errors.
- [~] Phase 5: NEXUS pushed; NEXUS-KDE pushed (Agents + Memory tabs, poppler); hyprland-ecosystem pushed (poppler, zenity). Its templates/nexus-config.toml has an uncommitted change from 2026-12-23 (butler + bm_george): left alone, waiting on the user. NEXUS-MACOS waits on Phase 4.
- [ ] Then: iPhone app connected to the laptop's NEXUS

## Notes for resuming

- Commit as NEXUS (`git -c user.name=NEXUS -c user.email=nexus@localhost commit`), one feature per commit.
- Never commit secrets, memory uploads, or personal data (city, username, email, voice IDs).
- Test with `.venv/bin/python -m pytest -q`; tests are isolated from the real config and mpv.
