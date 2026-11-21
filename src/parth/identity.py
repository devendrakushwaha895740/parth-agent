import base64
import hashlib
import hmac
import json
from typing import Any


class IdentityError(ValueError):
    pass


def verify_hs256(token: str, secret: str) -> dict[str, Any]:
    if not secret:
        raise IdentityError("JWT verification is not configured")
    try:
        header_part, payload_part, signature_part = token.split(".")
        header = json.loads(_decode(header_part))
        claims = json.loads(_decode(payload_part))
        signature = _decode_bytes(signature_part)
    except (ValueError, json.JSONDecodeError, TypeError) as exc:
        raise IdentityError("Malformed identity token") from exc
    if header.get("alg") != "HS256":
        raise IdentityError("Unsupported identity token algorithm")
    expected = hmac.new(
        secret.encode(), f"{header_part}.{payload_part}".encode(), hashlib.sha256
    ).digest()
    if not hmac.compare_digest(signature, expected):
        raise IdentityError("Invalid identity token signature")
    return claims


def _decode(value: str) -> str:
    return _decode_bytes(value).decode("utf-8")


def _decode_bytes(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
