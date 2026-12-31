# The NEXUS phone app, Away mode and offline use

NEXUS serves its own phone app: a full-screen web app you add to your iPhone's Home Screen. It
has no App Store, no Mac and no Apple account, and no server of anyone else's. The app talks only to NEXUS
on your laptop (or homelab) over your own private network.

| Tab | What you can do |
|---|---|
| **Chat** | Type, or **hold the mic and talk** (speech is recognised on the laptop; replies come back in NEXUS's voice). Steps NEXUS takes show as chips, and **approvals** appear as a card you can answer. |
| **Agents** | Start an agent with a goal, watch its plan and log live, pause, resume or stop it, and see scheduled goals. |
| **Memory** | Add photos (or take one), PDFs, documents and spreadsheets to the Memory library, save notes, search, switch items off or delete them. |
| **Laptop** | **Away mode** switch, battery, power draw, power profile, model, Normal/Cute personality. |

The colours follow your wallpaper, like the desktop sidebar.

## Set it up (Tailscale: works from anywhere)

[Tailscale](https://tailscale.com) makes a private, encrypted network between your own devices.
NEXUS stays on `127.0.0.1`, and `tailscale serve` publishes it over HTTPS **to your tailnet only**,
never to the internet. iPhones need HTTPS for the microphone and Home Screen apps; Tailscale
provides a real certificate.

1. On the laptop (you type these; they need your password):
   ```bash
   sudo pacman -S tailscale              # Debian/Ubuntu/Fedora: see tailscale.com/download
   sudo systemctl enable --now tailscaled
   sudo tailscale up                      # sign in once
   sudo tailscale set --operator=$USER    # lets NEXUS run `tailscale serve` without sudo
   ```
   In the Tailscale admin console, turn on **MagicDNS** and **HTTPS certificates** (DNS page).
2. Install the **Tailscale** app on the iPhone and sign in with the same account.
3. `nexus --setup-phone`. It checks Tailscale, asks before running `tailscale serve`, and asks
   before setting `[remote] enabled = true`. Restart NEXUS.
4. Sidebar → **Phone** → **Pair a phone** (or `nexus --pair` in a terminal). Scan the QR code with
   the iPhone camera. In Safari: **Share → Add to Home Screen**, open NEXUS from the Home Screen and
   type the code it shows. (Home Screen apps keep their own storage, which is why the code is typed there.)

Undo: `tailscale serve --https=443 off` and `[remote] enabled = false`.

## Set it up without the internet (homelab, LAN only)

```bash
nexus --setup-phone --lan 192.168.1.20     # this machine's address on your home network
```

NEXUS listens on that address only, with a certificate from its own small certificate authority
(made with `openssl`; the CA key never leaves `~/.local/share/nexus/remote/tls`). On the iPhone,
on the same Wi-Fi: open `https://192.168.1.20:8790/nexus-ca.crt`, install the profile (Settings →
General → VPN & Device Management), then switch it on under Settings → General → About →
**Certificate Trust Settings**. Then pair as above. Use a home-network address, never a public one.

To reach a homelab from outside without any company's coordination server, run your own
[Headscale](https://github.com/juanfont/headscale) and point Tailscale at it.

## Security

- **Pairing**: a one-time 8-character code (shown as a QR code) that works once, for 5 minutes. The
  phone gets its own random device token; NEXUS stores only its SHA-256 hash
  (`~/.local/share/nexus/remote/devices.json`, mode 0600). 8 wrong codes or tokens lock pairing for
  10 minutes. Unpair a phone from the Phone page; it's disconnected at once.
- **Only what a phone needs**: chat, voice, agents, the Memory library (uploads, not laptop paths),
  remembered facts, personality and model. Never the screen, the sidebar, settings or pairing more phones.
- **Approvals from the phone** can be switched off per device (Phone page) or for all
  (`[remote] allow_approvals = false`). Every approval, pairing and unpairing is written to the audit log.
- **Not reachable by web pages**: the Host and Origin headers must match (no DNS rebinding or cross-site
  use), and the app has a strict Content-Security-Policy and loads nothing from the internet.
- Text from NEXUS is always shown as text, never as HTML.
- **Notifications**: NEXUS's messages appear in the app while it's open. iOS push notifications
  would have to go through Apple's servers, so they're not used.

## Away mode

For when you leave the laptop but want NEXUS working: say “I'm heading out”, flip the switch on the
Phone page or in the app, or run `nexus --away on`.

- power-saver profile (`powerprofilesctl`), keyboard light off;
- the screen locks and turns off;
- the microphone, wake word and GPU speech server stop, and the model is unloaded between requests,
  so the graphics card can power down;
- the laptop is kept awake **even with the lid shut** (`systemd-inhibit`), so the phone can reach it;
- **battery budget**: on battery below `away.min_battery` % (20), running agents pause and you're told
  in the app; near empty (7 %) NEXUS lets the laptop sleep. The app shows battery, watts and the energy
  used while away;
- on Hyprland it locks with its own **Away screen**: your wallpaper dimmed, an accent orb, “Away”,
  the time and a status line (`󰁾 64 % 7.3 W · 󰚩 1 agent working · 󰄜 phone connected · 󰔟 away 1 h 15 min`).
  No blur or animations, 30 s refresh, so it costs next to nothing; your usual lock screen is untouched
  (`[away] styled_lock = false` uses it instead). Elsewhere the usual lock screen shows a status line;
- NEXUS's own background browser is closed (not while music plays or an agent works) and reopens
  when needed (`[away] close_browser`).

Unlock the laptop (or tap the switch, or `nexus --away off`) and everything is put back as it was.
Nothing is changed permanently. Each part can be switched off under `[away]`.

On a Mac: `pmset displaysleepnow` and `caffeinate`. macOS sleeps on lid close on battery whatever an
app asks, and Low Power Mode needs admin rights, so NEXUS leaves it alone.

## Offline mode

`[general] offline = true` guarantees nothing leaves the machine. It's enforced in code, not left to
the model:

- tools whose job is the internet (web search, web pages, news, weather, streaming music, YouTube,
  email, WhatsApp, Claude Code, cloud usage) aren't offered and refuse to run;
- cloud models are refused (local OpenAI-compatible servers are fine);
- ElevenLabs gives way to the local voice (`tts.local_fallback`);
- the WhatsApp bot and the update check don't start; Hugging Face downloads are switched off.

Local models (Ollama), local voices, Phonon/whisper speech recognition, the Memory library, agents,
routines and the phone app keep working. Install models and voices before going offline.

## Phonon speech recognition

`nexus --setup-phonon` installs [Phonon 2.5](https://github.com/fermionresearch/phonon) by Fermion
Research in its own folder (`~/.local/share/nexus/phonon`, CPU PyTorch) and downloads the English
model (~160 MB) once. With `[voice.stt] engine = "auto"` (the default) NEXUS uses it when it's
installed, with whisper.cpp behind it if Phonon fails. It runs on the CPU (the graphics card stays free
for the language model), behind a private Unix socket, and names NEXUS has learned are passed as
hotwords. `phonon_model = "phonon-2.5"` covers 25 languages. `engine = "whisper"` goes back to whisper.cpp.

Phonon's code is Apache-2.0. Its weights are CC-BY-4.0, derived from NVIDIA's Parakeet TDT 0.6B v3.
