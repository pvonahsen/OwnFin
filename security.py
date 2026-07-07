"""Password hashing for the per-owner settings password (a cosmetic UI lock,
not a real auth system — see routers/auth.py). Uses stdlib hashlib.scrypt,
no extra dependency.

Stored format: "scrypt$<salt_hex>$<digest_hex>". Anything not matching this
prefix is treated as a legacy plaintext password by callers (see
routers/auth.py's verify()), which opportunistically upgrades it to a hash
on the next successful login.
"""
import hashlib
import hmac
import os

_PREFIX = "scrypt$"
_N, _R, _P, _DKLEN = 2**14, 8, 1, 32


def is_hashed(stored: str) -> bool:
    return stored.startswith(_PREFIX)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=_DKLEN)
    return f"{_PREFIX}{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Only valid for stored values where is_hashed(stored) is True."""
    try:
        _, salt_hex, digest_hex = stored.split("$", 2)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    actual = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=_DKLEN)
    return hmac.compare_digest(actual, expected)
