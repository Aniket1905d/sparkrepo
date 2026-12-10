import time
import logging
import uuid
import httpx
from sparkA2A.config import (
    SPARK_API_URL,
    SPARK_TOKEN_URL,
    SPARK_CLIENT_ID,
    SPARK_CLIENT_SECRET,
    WEBHOOK_URL,
)

logger = logging.getLogger(__name__)

_token_cache = {"access_token": None, "expires_at": 0}


def _get_spark_token() -> str:
    if _token_cache["access_token"] and time.time() < _token_cache["expires_at"] - 60:
        return _token_cache["access_token"]

    with httpx.Client(timeout=15) as client:
        resp = client.post(
            SPARK_TOKEN_URL,
            data={"grant_type": "client_credentials"},
            auth=(SPARK_CLIENT_ID, SPARK_CLIENT_SECRET),
        )
        resp.raise_for_status()
        data = resp.json()

    _token_cache["access_token"] = data["access_token"]
    _token_cache["expires_at"] = time.time() + data.get("expires_in", 3600)
    logger.info("[spark_client] Token acquired/refreshed")
    return _token_cache["access_token"]


def send_to_spark(
    user_uid: str,
    upn: str,
    question: str,
    context_id: str = None,
    message_id: str = None,
) -> dict:
    token = _get_spark_token()
    outgoing_message_id = message_id or f"bluebot-user-{uuid.uuid4()}"

    message_payload = {
        "role": "ROLE_USER",
        "messageId": outgoing_message_id,
        "parts": [{"type": "text", "text": question}],
        "metadata": {"userPrincipalName": upn},
    }

    if context_id:
        message_payload["contextId"] = context_id

    body = {
        "message": message_payload,
        "configuration": {
            "taskPushNotificationConfig": {"url": WEBHOOK_URL}
        },
    }

    with httpx.Client(timeout=30) as client:
        resp = client.post(
            SPARK_API_URL,
            json=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        resp.raise_for_status()
        return resp.json()
