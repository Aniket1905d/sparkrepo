import time
import logging
import hashlib
import hmac
import json
import base64
from sparkA2A.config import WEBHOOK_OAUTH_CLIENT_ID, WEBHOOK_OAUTH_CLIENT_SECRET

logger = logging.getLogger(__name__)

TOKEN_EXPIRY_SECONDS = 3600
# Signing key derived from the client secret — used to sign and verify tokens
_SIGNING_KEY = WEBHOOK_OAUTH_CLIENT_SECRET.encode("utf-8") if WEBHOOK_OAUTH_CLIENT_SECRET else b""


def _base64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("utf-8")


def _base64url_decode(s: str) -> bytes:
    padding = 4 - len(s) % 4
    if padding != 4:
        s += "=" * padding
    return base64.urlsafe_b64decode(s)


def generate_token(client_id: str, scope: str = "") -> dict:
    """Generate a signed JWT token for the given client."""
    now = int(time.time())
    payload = {
        "client_id": client_id,
        "scope": scope,
        "iat": now,
        "exp": now + TOKEN_EXPIRY_SECONDS,
    }

    header = {"alg": "HS256", "typ": "JWT"}
    header_b64 = _base64url_encode(json.dumps(header).encode())
    payload_b64 = _base64url_encode(json.dumps(payload).encode())

    signature_input = f"{header_b64}.{payload_b64}".encode()
    signature = hmac.new(_SIGNING_KEY, signature_input, hashlib.sha256).digest()
    signature_b64 = _base64url_encode(signature)

    token = f"{header_b64}.{payload_b64}.{signature_b64}"

    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": TOKEN_EXPIRY_SECONDS,
    }


def validate_token(token: str) -> dict:
    """Validate a JWT token. Returns the payload if valid, None if invalid."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None

        header_b64, payload_b64, signature_b64 = parts

        # Verify signature
        signature_input = f"{header_b64}.{payload_b64}".encode()
        expected_signature = hmac.new(_SIGNING_KEY, signature_input, hashlib.sha256).digest()
        actual_signature = _base64url_decode(signature_b64)

        if not hmac.compare_digest(expected_signature, actual_signature):
            logger.warning("[oauth_server] Token signature invalid")
            return None

        # Decode payload
        payload = json.loads(_base64url_decode(payload_b64))

        # Check expiry
        if payload.get("exp", 0) < int(time.time()):
            logger.warning("[oauth_server] Token expired")
            return None

        # Check client_id matches
        if payload.get("client_id") != WEBHOOK_OAUTH_CLIENT_ID:
            logger.warning("[oauth_server] Token client_id mismatch")
            return None

        return payload

    except Exception as exc:
        logger.warning(f"[oauth_server] Token validation failed: {exc}")
        return None


def validate_credentials(client_id: str, client_secret: str) -> bool:
    """Check if the provided credentials match the configured values."""
    if not WEBHOOK_OAUTH_CLIENT_ID or not WEBHOOK_OAUTH_CLIENT_SECRET:
        logger.error("[oauth_server] WEBHOOK_OAUTH_CLIENT_ID or SECRET not configured")
        return False
    return client_id == WEBHOOK_OAUTH_CLIENT_ID and client_secret == WEBHOOK_OAUTH_CLIENT_SECRET
