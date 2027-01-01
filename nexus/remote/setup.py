"""Command-line helpers: ``nexus --pair``, ``--away on|off``, ``--setup-phone`` and ``--setup-phonon``.

Setup asks before every change, never uses sudo itself (it prints the commands for you to run),
and edits config.toml line by line so your comments stay.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

PHONON_DIR = Path.home() / ".local/share/nexus/phonon"


# ── config.toml, edited in place ─────────────────────────────────────────
def _toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(str(v))


def set_toml_key(path: Path, section: str, key: str, value: Any) -> None:
    """Set ``[section] key = value`` keeping everything else (comments included) as it is."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    header = re.compile(r"^\s*\[([^\]]+)\]\s*(#.*)?$")
    current, start, end = None, None, len(lines)
    for i, line in enumerate(lines):
        m = header.match(line)
        if m:
            if current == section:
                end = i
                break
            current = m.group(1).strip()
            if current == section:
                start = i
    new = f"{key} = {_toml_value(value)}"
    if start is None:
        lines += (["", f"[{section}]"] if lines else [f"[{section}]"]) + [new]
    else:
        pat = re.compile(rf"^\s*#?\s*{re.escape(key)}\s*=")
        for i in range(start + 1, end):
            if pat.match(lines[i]) and not lines[i].lstrip().startswith("##"):
                comment = ""
                if "#" in lines[i] and not lines[i].lstrip().startswith("#"):
                    tail = lines[i].split("#", 1)[1]
                    comment = f"  #{tail}" if '"' not in tail else ""
                lines[i] = new + comment
                break
        else:
            at = end
            while at > start + 1 and not lines[at - 1].strip():
                at -= 1
            lines.insert(at, new)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".toml.tmp")
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600  # keep the file's permissions (often 600)
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(tmp, mode)  # not narrowed by the umask
    tmp.replace(path)


def _ask(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        print(f"{question} [y/N] y")
        return True
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


# ── talking to the running NEXUS (shell socket) ──────────────────────────
def _shell(msg: dict[str, Any], want: str, timeout: float = 8.0) -> dict[str, Any] | None:
    from nexus.ui.shell_server import socket_path

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(str(socket_path()))
        s.sendall(json.dumps({"cmd": "remote"}).encode() + b"\n")  # don't count as the on-screen shell
        s.sendall(json.dumps(msg).encode() + b"\n")
        buf = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                return None
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if m.get("t") in (want, "toast") and not (m.get("t") == "toast" and want == "hello"):
                    return m


def _shell_cmd(msg: dict[str, Any]) -> None:
    from nexus.ui.shell_server import socket_path

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(str(socket_path()))
        s.sendall(json.dumps({"cmd": "remote"}).encode() + b"\n" + json.dumps(msg).encode() + b"\n")
        s.recv(65536)


def pair() -> int:
    """Show a pairing code + QR code for the phone app."""
    # the CLI talks to the shell socket as a management client, not as a phone relay
    from nexus.ui.shell_server import socket_path

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(8)
            s.connect(str(socket_path()))
            s.sendall(json.dumps({"cmd": "remote", "action": "pair"}).encode() + b"\n")
            buf, reply = b"", None
            while reply is None:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf and reply is None:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        m = json.loads(line)
                    except ValueError:
                        continue
                    if m.get("t") in ("remote_pair", "toast"):
                        reply = m
    except (FileNotFoundError, ConnectionRefusedError, OSError):
        print("NEXUS is not running. Start it with `nexus`.", file=sys.stderr)
        return 1
    if reply is None or reply.get("t") == "toast":
        print((reply or {}).get("text", "NEXUS didn't answer"), file=sys.stderr)
        return 1
    print(f"\n  Open on your phone:  {reply['link']}\n")
    if shutil.which("qrencode"):
        subprocess.run(["qrencode", "-t", "ansiutf8", "-m", "2", reply["link"]], check=False)
    print(f"  Or type this code in the NEXUS app:  {reply['code']}   (works once, for {reply['seconds'] // 60} minutes)\n")
    if not reply.get("tailscale"):
        print("  Note: Tailscale isn't set up, so this address only works on the laptop itself.\n"
              "  Run `nexus --setup-phone` to reach NEXUS from your phone.\n")
    return 0


def away(state: str) -> int:
    on = state.lower() in ("on", "1", "true", "yes")
    try:
        _shell_cmd({"cmd": "away", "on": on})
    except (FileNotFoundError, ConnectionRefusedError, OSError):
        print("NEXUS is not running. Start it with `nexus`.", file=sys.stderr)
        return 1
    print("Away mode on: low power, screen dimmed and locked. NEXUS and its agents keep running." if on
          else "Away mode off: everything is back the way it was.")
    return 0


def rename(name: str, also: list[str]) -> int:
    """New name now if NEXUS is running (wake word, prompts, sidebar), else saved for next start."""
    from nexus.companion import naming
    from nexus.core.config import ConfigError, load_config, save_user_settings

    try:
        cfg = load_config()
        name, also = naming.plan(cfg.general.assistant_name, [], name=name, add=also)
    except (ValueError, ConfigError) as exc:
        print(f"Can't use that name: {exc}", file=sys.stderr)
        return 1
    try:
        _shell_cmd({"cmd": "rename", "name": name, "also": also})
        live = True
    except (FileNotFoundError, ConnectionRefusedError, OSError):
        save_user_settings(naming.updates_for(name, also), cfg.paths.config_file)
        live = False
    keyword, aliases = naming.wake_words(name, also)
    print(f"Renamed to {name}" + (f" (also answers to {', '.join(also)})" if also else "") + ".")
    print(f"Wake word: \"{keyword}\" (also hears: {', '.join(aliases[:6]) or '-'})")
    if cfg.voice.wakeword.engine == "openwakeword":
        print("Note: voice.wakeword.engine is openwakeword, whose model has a fixed word; set engine = \"keyword\" to wake on the new name.")
    print("Applied now." if live else "Saved; it takes effect the next time NEXUS starts.")
    return 0


def discover_whatsapp(token: str, http=None) -> dict[str, Any]:
    """From a system-user token: the app, the WhatsApp Business Accounts it may manage, and their numbers."""
    import httpx

    from nexus.channels.whatsapp import GRAPH

    client = http or httpx.Client(timeout=20)
    r = client.get(f"{GRAPH}/debug_token", params={"input_token": token, "access_token": token})
    data = r.json().get("data", {}) if r.status_code == 200 else {}
    if not data.get("is_valid"):
        msg = data.get("error", {}).get("message") or r.text[:200]
        raise ValueError(f"Meta says the token isn't valid: {msg}")
    scopes = {g.get("scope"): g.get("target_ids") or [] for g in data.get("granular_scopes", [])}
    missing = [x for x in ("whatsapp_business_messaging", "whatsapp_business_management") if x not in scopes]
    if missing:
        raise ValueError(f"The token is missing permission(s): {', '.join(missing)}. Generate it again with them ticked.")
    accounts = []
    for waba in scopes.get("whatsapp_business_management", []):
        n = client.get(f"{GRAPH}/{waba}/phone_numbers", headers={"Authorization": f"Bearer {token}"},
                       params={"fields": "id,display_phone_number,verified_name"})
        nums = n.json().get("data", []) if n.status_code == 200 else []
        accounts.append({"id": str(waba), "numbers": [{"id": str(x.get("id")), "number": x.get("display_phone_number", ""),
                                                       "name": x.get("verified_name", "")} for x in nums]})
    if not accounts:
        raise ValueError("The token can't see any WhatsApp account. In System users → Assign assets, give it your "
                         "WhatsApp account (Full control), then generate the token again.")
    return {"app_id": str(data.get("app_id", "")), "expires": int(data.get("expires_at") or 0), "accounts": accounts}


def _save_secret(name: str, value: str) -> None:
    from nexus.security import keys

    f = keys.key_file(name)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.parent.chmod(0o700)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as out:
        out.write(value.strip())
    f.chmod(0o600)


def setup_whatsapp(assume_yes: bool = False) -> int:
    """Paste the token and app secret (hidden); everything else is read from Meta."""
    import getpass
    import time

    from nexus.core.config import load_config
    from nexus.security import keys

    cfg = load_config()
    print("NEXUS WhatsApp setup (docs/WHATSAPP.md)\n"
          "You need: a system-user token and the app secret (App settings → Basic). Both are stored only in\n"
          f"{keys.key_file('x').parent} (readable by you only) and never printed.\n")
    token = keys.read_key("whatsapp_token")
    if token and not _ask("A token is already saved. Keep it?", assume_yes):
        token = ""
    if not token:
        token = getpass.getpass("Paste the system-user token (hidden): ").strip()
    try:
        found = discover_whatsapp(token)
    except Exception as exc:
        print(f"\n{exc}", file=sys.stderr)
        return 1
    _save_secret("whatsapp_token", token)
    if not keys.read_key("whatsapp_app_secret"):
        secret = getpass.getpass("Paste the App secret (hidden): ").strip()
        if not secret:
            print("No app secret given; NEXUS needs it to check that messages really come from Meta.", file=sys.stderr)
            return 1
        _save_secret("whatsapp_app_secret", secret)
    numbers = [(a["id"], n) for a in found["accounts"] for n in a["numbers"]]
    if not numbers:
        print("Your WhatsApp account has no phone number yet (API Setup → From adds the free test number).", file=sys.stderr)
        return 1
    pick = 0
    if len(numbers) > 1:
        for i, (_, n) in enumerate(numbers, 1):
            print(f"  {i}. {n['number']}  {n['name']}")
        choice = input(f"Which number should NEXUS use? [1-{len(numbers)}] ").strip() or "1"
        pick = max(0, min(len(numbers) - 1, int(choice) - 1)) if choice.isdigit() else 0
    waba, num = numbers[pick]
    path = cfg.paths.config_file
    for key, value in (("phone_number_id", num["id"]), ("business_account_id", waba), ("app_id", found["app_id"])):
        set_toml_key(path, "whatsapp", key, value)
    print(f"\nFound: number {num['number']} (ID {num['id']}), WhatsApp account {waba}, app {found['app_id']}.")
    if found["expires"]:
        days = max(0, int((found["expires"] - time.time()) / 86400))
        print(f"The token expires in {days} days; run this again with a new one before then.")
    if not cfg.whatsapp.owner_number:
        print("Set whatsapp.owner_number (your own number) in config.toml; nobody else is answered.")
    if _ask("Turn the WhatsApp bot on now (and whenever NEXUS starts)?", assume_yes):
        set_toml_key(path, "whatsapp", "enabled", True)
        print("On. Restart NEXUS, then message the test number from your phone.")
    return 0


# ── setup ────────────────────────────────────────────────────────────────
def setup_phone(assume_yes: bool = False, lan: str = "") -> int:
    from nexus.core.config import load_config

    cfg = load_config()
    path = cfg.paths.config_file
    print("NEXUS phone app setup\n")
    if lan:
        print(f"LAN mode: NEXUS listens on {lan}:{cfg.remote.port} with its own certificate (no internet needed).\n"
              "Only use an address on your home network, never a public one.")
        if not _ask(f"Turn the phone app on in {path} (listen = \"lan\", lan_address = {lan})?", assume_yes):
            return 1
        set_toml_key(path, "remote", "enabled", True)
        set_toml_key(path, "remote", "listen", "lan")
        set_toml_key(path, "remote", "lan_address", lan)
        print(f"\nDone. Restart NEXUS, then on the iPhone (same Wi-Fi):\n"
              f"  1. open https://{lan}:{cfg.remote.port}/nexus-ca.crt and install the profile\n"
              "     (Settings → General → VPN & Device Management), then turn it on in\n"
              "     Settings → General → About → Certificate Trust Settings;\n"
              f"  2. run `nexus --pair` and open the link.")
        return 0

    from nexus.remote.server import tailscale_exe

    ts = tailscale_exe()
    if not ts:
        print("Tailscale isn't installed. It makes a private, encrypted network between your own devices,\n"
              "so the phone can reach NEXUS from anywhere without opening anything to the internet.\n\n"
              "Install it yourself (these need your password):\n"
              "  sudo pacman -S tailscale            # Arch;  Debian/Ubuntu: see tailscale.com/download\n"
              "  (macOS: install the Tailscale app from the App Store or tailscale.com and sign in; skip the rest)\n"
              "  sudo systemctl enable --now tailscaled\n"
              "  sudo tailscale up                    # sign in once in the browser\n"
              f"  sudo tailscale set --operator=$USER  # lets NEXUS publish the app without sudo\n\n"
              "Install the Tailscale app on the iPhone and sign in with the same account.\n"
              "Then run `nexus --setup-phone` again.\n\n"
              "No internet at all (homelab)? Use `nexus --setup-phone --lan <this machine's LAN IP>` instead.")
        return 1
    try:
        status = json.loads(subprocess.run([ts, "status", "--json"], capture_output=True, text=True, timeout=10).stdout)
    except (ValueError, subprocess.SubprocessError, OSError):
        status = {}
    if status.get("BackendState") != "Running":
        print("Tailscale is installed but not connected. Run `sudo tailscale up` (and sign in), then try again.")
        return 1
    name = str(status.get("Self", {}).get("DNSName", "")).rstrip(".")
    print(f"Tailscale is connected: this laptop is {name}.\n")
    port = cfg.remote.port
    print(f"`tailscale serve` will publish NEXUS's phone app (127.0.0.1:{port}) at https://{name}/\n"
          "to your own tailnet devices only. It is not visible on the internet (that would be `funnel`).")
    if not _ask("Run `tailscale serve` for the phone app now?", assume_yes):
        return 1
    r = subprocess.run([ts, "serve", "--bg", "--https=443", f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()
        print(f"tailscale serve failed: {msg[-400:]}")
        if "access denied" in msg.lower() or "operator" in msg.lower():
            print("Run `sudo tailscale set --operator=$USER` once, then `nexus --setup-phone` again.")
        if "HTTPS" in msg or "cert" in msg.lower():
            print("Turn on MagicDNS and HTTPS certificates in the Tailscale admin console (DNS page), then try again.")
        return 1
    if not _ask(f"Turn the phone app on in {path}?", assume_yes):
        return 1
    set_toml_key(path, "remote", "enabled", True)
    set_toml_key(path, "remote", "listen", "tailscale")
    print(f"\nDone. Restart NEXUS, then run `nexus --pair` (or Sidebar → Phone → Pair a phone)\n"
          f"and open the link on the iPhone in Safari: Share → Add to Home Screen.\n"
          f"To undo: `tailscale serve --https=443 off` and set [remote] enabled = false.")
    return 0


def setup_phonon(assume_yes: bool = False) -> int:
    """Install Phonon 2.5 (Fermion Research) in its own folder and make it NEXUS's speech engine."""
    from nexus.core.config import load_config

    cfg = load_config()
    model = cfg.voice.stt.phonon_model
    print("Phonon 2.5 by Fermion Research: offline speech recognition, more accurate than Whisper large-v3\n"
          "on English benchmarks, ~160 MB, runs on the CPU (your graphics card stays free).\n"
          "Code Apache-2.0, model weights CC-BY-4.0 (derived from NVIDIA Parakeet TDT 0.6B).\n\n"
          f"It goes in {PHONON_DIR} (its own Python environment with CPU-only PyTorch, ~1 GB),\n"
          f"then the {model} model is downloaded once (~160 MB) from Hugging Face.")
    if not _ask("Install it?", assume_yes):
        return 1
    uv = shutil.which("uv")
    venv = PHONON_DIR / ".venv"
    py = venv / "bin" / "python"
    try:
        if uv:
            subprocess.run([uv, "venv", "-q", "--python", "3.13", str(venv)], check=True)
            pip = [uv, "pip", "install", "-q", "--python", str(py)]
        else:
            subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
            pip = [str(py), "-m", "pip", "install", "-q"]
        if sys.platform.startswith("linux"):
            subprocess.run([*pip, "torch", "--index-url", "https://download.pytorch.org/whl/cpu"], check=True)
            subprocess.run([*pip, "fermion-research"], check=True)
        elif sys.platform == "darwin" and platform.machine() == "arm64":
            subprocess.run([*pip, "fermion-research[mlx]"], check=True)  # Apple GPU; MLX is Apple-silicon only
        else:
            subprocess.run([*pip, "fermion-research"], check=True)
        fermion = venv / "bin" / "fermion"
        sample = PHONON_DIR / "silence.wav"
        from nexus.voice.stt import to_wav_bytes

        import numpy as np

        sample.write_bytes(to_wav_bytes(np.zeros(8000, dtype=np.int16)))
        subprocess.run([str(fermion), "transcribe", model, "--download-only", str(sample)], check=True)
    except (subprocess.CalledProcessError, OSError) as exc:
        print(f"Installing Phonon failed: {exc}")
        return 1
    set_toml_key(cfg.paths.config_file, "voice.stt", "engine", "auto")
    print(f"\nPhonon is installed. NEXUS uses it from the next start (whisper.cpp stays as the fallback).\n"
          f"To go back to whisper.cpp only: set [voice.stt] engine = \"whisper\" in {cfg.paths.config_file}.")
    return 0
