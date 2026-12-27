#!/usr/bin/env python3
"""Optional encryption of the OFF-SITE database backups (set BACKUP_ENCRYPTION_KEY, 16+ characters).

LOSE THE KEY AND THE ENCRYPTED BACKUPS CANNOT BE RECOVERED.  Keep a copy of it outside the hosting provider.

Format: "SHBK1\\n" + 16 random bytes of salt, then 1 MiB chunks, each AES-256-GCM.  The key is derived from the passphrase
with scrypt and the salt, so every file has its own.  The chunk number is the nonce and the last chunk is marked, so a
changed, reordered or cut-off file is rejected.

Recovering without the app:   BACKUP_ENCRYPTION_KEY=... python backup_crypto.py decrypt downloaded.sqlite restored.sqlite
"""
from __future__ import annotations

import os
import sys

MAGIC = b"SHBK1\n"
SALT, TAG, CHUNK = 16, 16, 1024 * 1024
HEADER = len(MAGIC) + SALT
MIN_KEY = 16


class CryptoError(Exception):
    pass


def check_key(passphrase: str) -> None:
    if len(passphrase) < MIN_KEY:
        raise CryptoError(f"BACKUP_ENCRYPTION_KEY must be at least {MIN_KEY} characters long")
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM      # noqa: F401
    except ImportError as exc:
        raise CryptoError("BACKUP_ENCRYPTION_KEY is set but the 'cryptography' package is not installed") from exc


def _cipher(passphrase: str, salt: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return AESGCM(Scrypt(salt=salt, length=32, n=2 ** 14, r=8, p=1).derive(passphrase.encode("utf-8")))


def encrypted_size(plain: int) -> int:
    return HEADER + plain + TAG * max(1, -(-plain // CHUNK))


def is_encrypted(path: str) -> bool:
    with open(path, "rb") as fh:
        return fh.read(len(MAGIC)) == MAGIC


def _transform(source: str, dest: str, passphrase: str, encrypt: bool) -> None:
    check_key(passphrase)
    try:
        with open(source, "rb") as src, os.fdopen(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as out:
            if encrypt:
                salt = os.urandom(SALT)
                out.write(MAGIC + salt)
                size = CHUNK
            else:
                if src.read(len(MAGIC)) != MAGIC:
                    raise CryptoError("this file is not an encrypted backup")
                salt = src.read(SALT)
                size = CHUNK + TAG
            cipher, number, block = _cipher(passphrase, salt), 0, src.read(size)
            while True:
                following = src.read(size)
                nonce, last = number.to_bytes(12, "big"), b"\x01" if not following else b"\x00"
                if encrypt:
                    out.write(cipher.encrypt(nonce, block, MAGIC + salt + last))
                else:
                    try:
                        out.write(cipher.decrypt(nonce, block, MAGIC + salt + last))
                    except Exception as exc:
                        raise CryptoError("wrong BACKUP_ENCRYPTION_KEY, or the backup file is damaged") from exc
                if not following:
                    return
                block, number = following, number + 1
    except BaseException:
        if os.path.exists(dest):
            os.remove(dest)                                  # never leave a partial result behind
        raise


def encrypt_file(source: str, dest: str, passphrase: str) -> None:
    _transform(source, dest, passphrase, True)


def decrypt_file(source: str, dest: str, passphrase: str) -> None:
    _transform(source, dest, passphrase, False)


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in ("decrypt", "encrypt"):
        sys.exit("usage: python backup_crypto.py decrypt|encrypt SOURCE DEST   (key from BACKUP_ENCRYPTION_KEY)")
    try:
        _transform(sys.argv[2], sys.argv[3], os.environ.get("BACKUP_ENCRYPTION_KEY", ""), sys.argv[1] == "encrypt")
    except (CryptoError, OSError) as exc:
        sys.exit(f"error: {exc}")
    print("done:", sys.argv[3])
