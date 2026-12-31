"""NEXUS's own certificate authority, for the phone app on a LAN with no internet (remote.listen = "lan").

iPhones only allow the microphone and Home Screen apps over HTTPS. Without Tailscale, NEXUS makes
a small CA of its own (with openssl) and a certificate for your LAN address. You install the CA
on the phone once (open https://<address>:<port>/nexus-ca.crt, then Settings → General → About →
Certificate Trust Settings). The CA's key never leaves this folder (mode 0600).
"""

from __future__ import annotations

import ipaddress
import os
import shutil
import subprocess
from pathlib import Path


def ca_path(folder: Path) -> Path:
    return folder / "nexus-ca.crt"


def _openssl(*args: str) -> None:
    exe = shutil.which("openssl")
    if not exe:
        raise RuntimeError("the phone app on a LAN needs openssl")
    subprocess.run([exe, *args], check=True, capture_output=True, timeout=60)


def ensure(folder: Path, address: str) -> tuple[Path, Path]:
    """(cert, key) for ``address``, made (or remade for a new address) as needed."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    ca_key, ca_crt = folder / "ca.key", ca_path(folder)
    key, crt, stamp = folder / "server.key", folder / "server.crt", folder / "address"
    old = os.umask(0o077)
    try:
        if not (ca_key.is_file() and ca_crt.is_file()):
            _openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(ca_key))
            _openssl("req", "-x509", "-new", "-key", str(ca_key), "-sha256", "-days", "3650", "-out", str(ca_crt),
                     "-subj", "/CN=NEXUS local CA", "-addext", "basicConstraints=critical,CA:TRUE",
                     "-addext", "keyUsage=critical,keyCertSign,cRLSign")
        if not (key.is_file() and crt.is_file()) or (stamp.read_text().strip() if stamp.is_file() else "") != address:
            try:
                san = f"IP:{ipaddress.ip_address(address)}"
            except ValueError:
                san = f"DNS:{address}"
            csr = folder / "server.csr"
            ext = folder / "server.ext"
            ext.write_text(f"subjectAltName={san}\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature\n"
                           "basicConstraints=CA:FALSE\n")
            _openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(key))
            _openssl("req", "-new", "-key", str(key), "-out", str(csr), "-subj", f"/CN={address}")
            # iOS refuses server certificates valid for more than 825 days
            _openssl("x509", "-req", "-in", str(csr), "-CA", str(ca_crt), "-CAkey", str(ca_key), "-CAcreateserial",
                     "-days", "800", "-sha256", "-extfile", str(ext), "-out", str(crt))
            csr.unlink(missing_ok=True)
            ext.unlink(missing_ok=True)
            stamp.write_text(address + "\n")
    finally:
        os.umask(old)
    return crt, key
