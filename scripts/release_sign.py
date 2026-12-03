"""Sign a release's SHA256SUMS.txt for Dictator's in-app updater (Ed25519).

    python scripts/release_sign.py keygen --out <private-key-file>   # once: prints the public key for keys.py
    python scripts/release_sign.py sign dist/SHA256SUMS.txt           # CI: writes SHA256SUMS.txt.sig
    python scripts/release_sign.py verify dist/SHA256SUMS.txt         # checks the .sig against keys.py

The private key is a base64 raw 32-byte Ed25519 seed. CI reads it from the UPDATE_SIGNING_KEY secret and it never
appears in output. The public keys installed copies trust are in src/dictator/update/keys.py (PUBLIC_KEYS).

`sign` without UPDATE_SIGNING_KEY: fine (and says so) while PUBLIC_KEYS is empty; an error once it isn't, because
every installed copy would refuse an unsigned release.
"""
from __future__ import annotations

import argparse
import base64
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dictator.update.keys import PUBLIC_KEYS  # noqa: E402
from dictator.update.updater import verify_signature  # noqa: E402


def _private(seed_b64: str):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    seed = base64.b64decode(seed_b64.strip(), validate=True)
    if len(seed) != 32:
        raise SystemExit("UPDATE_SIGNING_KEY must be a base64 32-byte Ed25519 seed")
    return Ed25519PrivateKey.from_private_bytes(seed)


def _public_b64(key) -> str:
    from cryptography.hazmat.primitives import serialization

    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def keygen(out: Path) -> int:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    if out.exists():
        raise SystemExit(f"{out} exists; refusing to overwrite a signing key")
    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())
    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as fh:
        fh.write(base64.b64encode(seed).decode() + "\n")
    print(f"private key written to {out} (keep it secret; store it as the UPDATE_SIGNING_KEY secret)")
    print(f"public key for src/dictator/update/keys.py: {_public_b64(key)}")
    return 0


def sign(path: Path) -> int:
    secret = os.environ.get("UPDATE_SIGNING_KEY", "").strip()
    if not secret:
        if PUBLIC_KEYS:
            print("::error::UPDATE_SIGNING_KEY is not set, but this version's users only install signed updates")
            return 1
        print("::notice::no UPDATE_SIGNING_KEY: the release is checked by SHA-256 only (keys.py has no keys yet)")
        return 0
    key = _private(secret)
    data = path.read_bytes()
    signature = base64.b64encode(key.sign(data)).decode()
    sig_path = path.with_name(path.name + ".sig")
    sig_path.write_text(signature + "\n", encoding="ascii")
    public = _public_b64(key)
    if PUBLIC_KEYS and public not in PUBLIC_KEYS:
        print("::error::UPDATE_SIGNING_KEY doesn't match any public key in src/dictator/update/keys.py")
        return 1
    if not verify_signature(data, signature.encode(), (public,)):
        print("::error::the signature doesn't verify")
        return 1
    print(f"signed {path.name} -> {sig_path.name} (public key {public})")
    return 0


def verify(path: Path) -> int:
    sig_path = path.with_name(path.name + ".sig")
    if not PUBLIC_KEYS:
        print("keys.py has no public keys; nothing to verify against")
        return 1
    ok = verify_signature(path.read_bytes(), sig_path.read_bytes(), PUBLIC_KEYS)
    print("signature OK" if ok else "signature WRONG")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen")
    k.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("sign")
    s.add_argument("file", type=Path)
    v = sub.add_parser("verify")
    v.add_argument("file", type=Path)
    args = p.parse_args(argv)
    if args.cmd == "keygen":
        return keygen(args.out)
    if args.cmd == "sign":
        return sign(args.file)
    return verify(args.file)


if __name__ == "__main__":
    raise SystemExit(main())
