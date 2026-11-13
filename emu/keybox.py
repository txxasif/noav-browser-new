"""emu.keybox — validate and install Android attestation keyboxes (x86_64 fleet).

A keybox is the borrowed root of trust for TEESimulator / TrickyStore: a real
device's EC key plus the certificate chain that terminates at **Google's
hardware attestation root**. It is the only artifact that makes Play Integrity
say DEVICE/STRONG on a device without a TEE (see
`01 Projects/Meta Creator/Redroid/R&D — IG Device Trust ...`, §5/§11).

Google revokes leaked keyboxes by certificate serial — the public CRL is
`https://android.googleapis.com/attestation/status` (1769 entries on 2026-10-30,
1743 `KEY_COMPROMISE`). This module mirrors what `keybox-lite` does on arm64,
because that tool does not run on our platform:

    python -m emu.keybox crl                       # refresh + show CRL stats
    python -m emu.keybox check keybox.xml          # structure + chain + CRL + expiry
    python -m emu.keybox install localhost:5570 keybox.xml
    python -m emu.keybox status localhost:5570     # what the device has now

`check` exits non-zero when the keybox is unusable, so it can gate a rotation
script. Nothing here invents a key: an unrevoked keybox can only be *obtained*.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

CRL_URL = "https://android.googleapis.com/attestation/status"
CRL_TTL = 6 * 3600
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT_DIR, "data", "attestation_crl.json")

DEVICE_PATHS = (
    "/data/adb/teesim/keybox.xml",
    "/data/adb/tricky_store/keybox.xml",
    "/data/misc/keystore/omk/keybox.xml",
)
GOOGLE_ROOT_HINT = "google hardware attestation root"


# ---------------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------------
def load(path: str):
    """Parse a keybox.xml -> (private_key_pem:str, [x509 certs leaf..root])."""
    from cryptography import x509

    root = ET.parse(path).getroot()
    key_el = root.find(".//Key")
    if key_el is None:
        raise ValueError("keybox: no <Key> element")
    priv = key_el.findtext("PrivateKey") or ""
    if "BEGIN" not in priv:
        raise ValueError("keybox: no PEM private key")
    chain_el = key_el.find("CertificateChain")
    if chain_el is None:
        raise ValueError("keybox: no <CertificateChain>")
    certs = []
    for c in chain_el.findall("Certificate"):
        pem = (c.text or "").strip()
        if "BEGIN CERTIFICATE" not in pem:
            continue
        certs.append(x509.load_pem_x509_certificate(pem.encode()))
    if not certs:
        raise ValueError("keybox: empty certificate chain")
    return priv, certs


# ---------------------------------------------------------------------------
# CRL
# ---------------------------------------------------------------------------
def crl(refresh: bool = False) -> Dict[str, dict]:
    """Google's attestation revocation list, cached for CRL_TTL."""
    if not refresh and os.path.exists(CACHE):
        try:
            blob = json.load(open(CACHE))
            if time.time() - blob.get("_fetched", 0) < CRL_TTL:
                return blob.get("entries", {})
        except Exception:
            pass
    with urllib.request.urlopen(CRL_URL, timeout=30) as r:
        entries = json.loads(r.read().decode("utf-8")).get("entries", {})
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump({"_fetched": time.time(), "entries": entries}, open(CACHE, "w"))
    return entries


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------
def validate(path: str, entries: Optional[Dict[str, dict]] = None) -> Tuple[bool, List[str], Dict]:
    """Return (ok, problems, facts). Checks what actually decides a verdict."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, padding

    problems: List[str] = []
    facts: Dict = {}
    priv_pem, certs = load(path)
    leaf, root = certs[0], certs[-1]
    facts["chain_len"] = len(certs)
    facts["root_subject"] = root.subject.rfc4514_string()
    facts["leaf_serial"] = str(leaf.serial_number)
    facts["serials"] = [str(c.serial_number) for c in certs]
    facts["not_after"] = leaf.not_valid_after_utc.isoformat()

    # 1. key <-> leaf must match (a mismatched pair cannot sign attestations)
    try:
        priv = serialization.load_pem_private_key(priv_pem.encode(), password=None)
        if isinstance(priv, ec.EllipticCurvePrivateKey):
            pub = priv.public_key().public_numbers()
            lpub = leaf.public_key().public_numbers()
            if (pub.x, pub.y, pub.curve.name) != (lpub.x, lpub.y, lpub.curve.name):
                problems.append("private key does not match the leaf certificate")
        facts["key_type"] = "EC"
    except Exception as exc:
        problems.append(f"private key unreadable: {exc}")

    # 2. chain signatures (leaf -> root)
    for i in range(len(certs) - 1):
        child, parent = certs[i], certs[i + 1]
        try:
            pk = parent.public_key()
            if hasattr(pk, "verify"):
                pk.verify(child.signature, child.tbs_certificate_bytes, padding.PKCS1v15(), child.signature_hash_algorithm) \
                    if child.signature_algorithm_oid.dotted_string.startswith("1.2.840.113549.1.1.") else \
                    pk.verify(child.signature, child.tbs_certificate_bytes, ec.ECDSA(child.signature_hash_algorithm))
        except Exception:
            problems.append(f"chain signature {i}->{i + 1} invalid")
    if root.subject != root.issuer:
        problems.append("chain does not terminate in a self-signed root")

    # 3. Google root (the exact substring real keyboxes carry)
    if GOOGLE_ROOT_HINT not in root.subject.rfc4514_string().lower():
        problems.append("root is not the Google Hardware Attestation Root -> "
                        "verifiers will reject it (AOSP software root)")

    # 4. validity window
    now = time.time()
    if leaf.not_valid_after_utc.timestamp() < now:
        problems.append("leaf certificate expired")
    if leaf.not_valid_before_utc.timestamp() > now:
        problems.append("leaf certificate not yet valid")

    # 5. revocation (authoritative)
    try:
        entries = entries if entries is not None else crl()
        for s in facts["serials"]:
            if s in entries:
                problems.append(f"REVOKED certificate {s} ({entries[s].get('reason')})")
        if facts["leaf_serial"] not in entries:
            facts["revocation"] = "not listed"
    except Exception as exc:
        problems.append(f"revocation check unavailable: {exc}")

    return (not problems), problems, facts


# ---------------------------------------------------------------------------
# device side
# ---------------------------------------------------------------------------
def status(serial: str) -> Dict[str, object]:
    from .adb import Device

    dev = Device(serial)
    dev.connect()
    out: Dict[str, object] = {"serial": serial, "found": None}
    for p in DEVICE_PATHS:
        _, o2, _ = dev.shell(f"su 0 test -f {p} && echo yes", timeout=15)
        if "yes" in (o2 or ""):
            out["found"] = p
            _, ls, _ = dev.shell(f"su 0 ls -l {p}", timeout=15)
            out["ls"] = (ls or "").strip()
            break
    _, mods, _ = dev.shell("su 0 ls /data/adb/modules", timeout=15)
    out["modules"] = [m for m in (mods or "").split() if m in ("teesim", "tricky_store", "oh_my_keymint")]
    return out


def install(serial: str, path: str) -> str:
    """Push a validated keybox to the device and place it where the TEE module reads it."""
    from .adb import Device

    ok, problems, _ = validate(path)
    if not ok:
        raise RuntimeError("keybox rejected: " + "; ".join(problems))
    dev = Device(serial)
    dev.connect()
    st = status(serial)
    target = st["found"] or ("/data/adb/teesim/keybox.xml" if "teesim" in st["modules"]
                             else "/data/adb/tricky_store/keybox.xml")
    tmp = "/data/local/tmp/keybox.new"
    dev.push(path, tmp)
    dev.shell(f"su 0 sh -c 'cp {tmp} {target} && chmod 644 {target} && rm -f {tmp}'", timeout=30)
    return target


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _main(argv: List[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "help"
    if cmd == "crl":
        e = crl(refresh=True)
        reasons: Dict[str, int] = {}
        for v in e.values():
            reasons[v.get("reason", "?")] = reasons.get(v.get("reason", "?"), 0) + 1
        print(f"CRL entries: {len(e)}")
        for k, n in sorted(reasons.items(), key=lambda kv: -kv[1]):
            print(f"  {k:<16} {n}")
        return 0
    if cmd == "check":
        p = argv[2]
        ok, problems, facts = validate(p)
        print(json.dumps({"ok": ok, "problems": problems, "facts": facts}, indent=2))
        return 0 if ok else 1
    if cmd == "install":
        print(install(argv[2], argv[3]))
        return 0
    if cmd == "status":
        print(json.dumps(status(argv[2]), indent=2))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    import sys

    raise SystemExit(_main(sys.argv))
