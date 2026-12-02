import pytest
from pydantic import ValidationError

from app.errors import AppError
from app.schemas import RegisterIn
from app.security import (create_access_token, decode_access_token, hash_password,
                          request_fingerprint, verify_password)


def test_password_hash_roundtrip():
    h = hash_password("Secret123")
    assert h != "Secret123" and verify_password("Secret123", h)
    assert not verify_password("wrong", h)
    assert not verify_password("x", "not-a-bcrypt-hash")


def test_jwt_roundtrip_and_tamper():
    token = create_access_token("user-1", "admin")
    claims = decode_access_token(token)
    assert claims["sub"] == "user-1" and claims["role"] == "admin"
    with pytest.raises(AppError):
        decode_access_token(token[:-2] + "xx")


def test_fingerprint_is_order_independent_and_sensitive():
    assert request_fingerprint({"a": 1, "b": 2}) == request_fingerprint({"b": 2, "a": 1})
    assert request_fingerprint({"a": 1}) != request_fingerprint({"a": 2})


@pytest.mark.parametrize("password", ["short1", "onlyletters", "12345678", "x" * 73 + "1"])
def test_register_rejects_weak_passwords(password):
    with pytest.raises(ValidationError):
        RegisterIn(email="a@b.kz", full_name="Ann", password=password)


def test_register_rejects_bad_email():
    with pytest.raises(ValidationError):
        RegisterIn(email="not-an-email", full_name="Ann", password="Passw0rd1")
