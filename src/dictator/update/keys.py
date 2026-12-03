"""Release-signing public keys (Ed25519, raw 32 bytes, base64).

A release's SHA256SUMS.txt must carry a valid signature (SHA256SUMS.txt.sig) by one of these keys before this build
installs it. The private key lives only in the GitHub Actions secret UPDATE_SIGNING_KEY (scripts/release_sign.py
signs with it). Rotating: add the new public key here in one release, sign the next ones with the new private key,
then drop the old public key a release later.

An empty tuple means "this build has no signing key": updates are then checked against SHA256SUMS.txt over HTTPS
only, and scripts/release_sign.py lets an unsigned release through.
"""
from __future__ import annotations

PUBLIC_KEYS: tuple[str, ...] = (
    "5LgTO9lW2nPE9tC5uz5TvoORM+RSP2YhUCXJGsvZrjs=",       # 2026-12-03, release signing key 1
)
