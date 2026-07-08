"""
Tests for security.py (password hashing for the settings password).

Key invariants:
- hash_password produces the "scrypt$salt$digest" format
- verify_password accepts the correct password, rejects wrong ones
- Two hashes of the same password differ (random salt)
- is_hashed distinguishes hashed values from legacy plaintext
"""
import security


def test_hash_password_has_expected_format():
    hashed = security.hash_password("hunter2")
    assert hashed.startswith("scrypt$")
    assert hashed.count("$") == 2


def test_verify_password_accepts_correct_password():
    hashed = security.hash_password("hunter2")
    assert security.verify_password("hunter2", hashed) is True


def test_verify_password_rejects_wrong_password():
    hashed = security.hash_password("hunter2")
    assert security.verify_password("wrong", hashed) is False


def test_hash_password_uses_random_salt():
    a = security.hash_password("hunter2")
    b = security.hash_password("hunter2")
    assert a != b
    # Both still verify correctly despite differing
    assert security.verify_password("hunter2", a)
    assert security.verify_password("hunter2", b)


def test_is_hashed_true_for_hashed_value():
    assert security.is_hashed(security.hash_password("x")) is True


def test_is_hashed_false_for_legacy_plaintext():
    assert security.is_hashed("plaintext-password") is False


def test_verify_password_malformed_stored_value_returns_false():
    assert security.verify_password("x", "scrypt$not-valid-hex") is False
