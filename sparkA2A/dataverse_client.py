import logging
import re
import time

import httpx
from sparkA2A.config import (
    DATAVERSE_URL,
    DATAVERSE_TOKEN_URL,
    DATAVERSE_OAUTH_PAYLOAD,
    CONVERSATIONS_TABLE,
    MESSAGES_TABLE,
    IS_READ_YES,
    IS_READ_NO,
    STATUS_ACTIVE,
    STATUS_COMPLETED,
)

logger = logging.getLogger(__name__)

_token_cache = {"access_token": None, "expires_at": 0}

_TICKET_REQUEST_STATES = {
    "TASK_STATE_INPUTREQUIRED",
    "TASK_STATE_INPUT_REQUIRED",
}
_TICKET_REQUEST_TEXT = re.compile(
    r"\bticket\b.*(?:go\s+ahead|create|raise).*(?:yes).*(?:no)",
    re.IGNORECASE | re.DOTALL,
)


def _get_dataverse_token() -> str:
    if _token_cache["access_token"] and time.time() < _token_cache["expires_at"] - 60:
        return _token_cache["access_token"]

    with httpx.Client(timeout=15) as client:
        resp = client.post(
            DATAVERSE_TOKEN_URL,
            content=DATAVERSE_OAUTH_PAYLOAD,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        resp.raise_for_status()
        data = resp.json()

    _token_cache["access_token"] = data["access_token"]
    _token_cache["expires_at"] = time.time() + data.get("expires_in", 3600)
    logger.info("[dataverse_client] Token acquired/refreshed")
    return _token_cache["access_token"]


def _headers() -> dict:
    token = _get_dataverse_token()
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "OData-MaxVersion": "4.0",
        "OData-Version": "4.0",
        "Prefer": "return=representation",
    }


def _api_url(table: str) -> str:
    return f"{DATAVERSE_URL}/api/data/v9.2/{table}"


# --- spark_conversations ---

def create_conversation(context_id: str, upn: str, user_uid: str) -> dict:
    payload = {
        "cr365_context_id": context_id,
        "cr365_upn": upn,
        "cr365_user_uid": user_uid,
        "cr365_status": STATUS_ACTIVE,
    }
    with httpx.Client(timeout=15) as client:
        resp = client.post(_api_url(CONVERSATIONS_TABLE), json=payload, headers=_headers())
        resp.raise_for_status()
        return resp.json()


def update_conversation(context_id: str, **fields) -> bool:
    record_id = _get_conversation_id(context_id)
    if not record_id:
        logger.warning(f"[dataverse_client] Conversation not found: {context_id}")
        return False

    update_payload = {}
    if "status" in fields:
        status_value = STATUS_COMPLETED if fields["status"] == "COMPLETED" else STATUS_ACTIVE
        update_payload["cr365_status"] = status_value

    with httpx.Client(timeout=15) as client:
        resp = client.patch(
            f"{_api_url(CONVERSATIONS_TABLE)}({record_id})",
            json=update_payload,
            headers=_headers(),
        )
        resp.raise_for_status()
    return True


def _get_conversation_id(context_id: str) -> str:
    filter_query = f"?$filter=cr365_context_id eq '{context_id}'&$top=1"
    with httpx.Client(timeout=15) as client:
        resp = client.get(
            _api_url(CONVERSATIONS_TABLE) + filter_query,
            headers=_headers(),
        )
        resp.raise_for_status()
        data = resp.json()

    records = data.get("value", [])
    if not records:
        return None
    return records[0].get("cr365_spark_conversationsid")


def conversation_exists(context_id: str) -> bool:
    return _get_conversation_id(context_id) is not None


def get_active_conversations_by_upn(upn: str, limit: int = 10) -> list[dict]:
    """Return active Spark conversations for a caller UPN, newest first."""
    normalized_upn = str(upn or "").strip()
    if not normalized_upn:
        return []

    safe_upn = normalized_upn.replace("'", "''")
    safe_limit = max(1, min(int(limit), 25))
    filter_query = (
        "?$select=cr365_spark_conversationsid,cr365_context_id,cr365_upn,createdon"
        f"&$filter=cr365_upn eq '{safe_upn}' "
        f"and cr365_status eq {STATUS_ACTIVE}"
        f"&$orderby=createdon desc&$top={safe_limit}"
    )
    with httpx.Client(timeout=15) as client:
        resp = client.get(
            _api_url(CONVERSATIONS_TABLE) + filter_query,
            headers=_headers(),
        )
        resp.raise_for_status()
        data = resp.json()

    return data.get("value", [])


def get_latest_active_conversation_by_upn(upn: str) -> dict:
    """Return the newest active Spark conversation for a caller UPN.

    Spark escalation requests do not include a conversation/context ID.  The
    caller ID supplied by Nexthink is the same UPN recorded when BlueBot first
    sends a conversation to Spark, so it is used to find the active context.
    """
    records = get_active_conversations_by_upn(upn, limit=1)
    if not records:
        return None
    return records[0]


def _recent_messages_for_contexts(
    context_ids: list[str],
    limit: int = 100,
) -> list[dict]:
    safe_context_ids = [
        str(context_id).strip().replace("'", "''")
        for context_id in context_ids
        if str(context_id or "").strip()
    ]
    if not safe_context_ids:
        return []
    safe_limit = max(1, min(int(limit), 100))
    context_filter = " or ".join(
        f"cr365_context_id eq '{context_id}'" for context_id in safe_context_ids
    )
    filter_query = (
        "?$select=cr365_spark_messagesid,cr365_context_id,cr365_message_id,"
        "cr365_spark_state,cr365_spark_response,createdon"
        f"&$filter=({context_filter})"
        f"&$orderby=createdon desc&$top={safe_limit}"
    )
    with httpx.Client(timeout=15) as client:
        resp = client.get(
            _api_url(MESSAGES_TABLE) + filter_query,
            headers=_headers(),
        )
        resp.raise_for_status()
        data = resp.json()
    return data.get("value", [])


def _is_ticket_request_message(message: dict) -> bool:
    state = str(message.get("cr365_spark_state", "")).strip().upper()
    if state not in _TICKET_REQUEST_STATES:
        return False
    text = str(message.get("cr365_spark_response", ""))
    return bool(_TICKET_REQUEST_TEXT.search(text))


def get_latest_ticket_request_conversation_by_upn(upn: str) -> dict:
    """Find the latest active conversation that actually requested a ticket.

    The escalation callback has no Spark context ID. UPN narrows the search to
    the user, while the stored INPUTREQUIRED ticket-confirmation message proves
    which active conversation initiated the escalation. This avoids attaching
    an escalation to an unrelated active Spark conversation for the same user.
    """
    conversations = get_active_conversations_by_upn(upn)
    by_context = {
        str(item.get("cr365_context_id", "")): item
        for item in conversations
        if item.get("cr365_context_id")
    }
    # The query is newest-first. The first qualifying message therefore
    # identifies the most recent active ticket-request conversation.
    messages = _recent_messages_for_contexts(list(by_context))
    for message in messages:
        if not _is_ticket_request_message(message):
            continue
        context_id = str(message.get("cr365_context_id", ""))
        conversation = by_context.get(context_id)
        if conversation:
            enriched = dict(conversation)
            enriched["ticketRequestMessage"] = message
            return enriched
    return None


# --- spark_messages ---

def message_exists(message_id: str) -> bool:
    return get_message_by_id(message_id) is not None


def get_message_by_id(message_id: str) -> dict:
    safe_message_id = str(message_id or "").replace("'", "''")
    if not safe_message_id:
        return None
    filter_query = f"?$filter=cr365_message_id eq '{safe_message_id}'&$top=1"
    with httpx.Client(timeout=15) as client:
        resp = client.get(
            _api_url(MESSAGES_TABLE) + filter_query,
            headers=_headers(),
        )
        resp.raise_for_status()
        data = resp.json()
    records = data.get("value", [])
    return records[0] if records else None


def insert_message(
    context_id: str,
    message_id: str,
    spark_state: str,
    spark_response: str,
    is_read: bool = False,
) -> dict:
    if message_id and message_exists(message_id):
        logger.info(f"[dataverse_client] Duplicate message_id={message_id}, skipping")
        return None

    payload = {
        "cr365_context_id": context_id,
        "cr365_message_id": message_id,
        "cr365_spark_state": spark_state,
        "cr365_spark_response": spark_response,
        "cr365_is_read": IS_READ_YES if is_read else IS_READ_NO,
    }

    with httpx.Client(timeout=15) as client:
        resp = client.post(_api_url(MESSAGES_TABLE), json=payload, headers=_headers())
        resp.raise_for_status()
        return resp.json()


def upsert_message(
    context_id: str,
    message_id: str,
    spark_state: str,
    spark_response: str,
    is_read: bool = False,
) -> dict:
    """Insert an audit message or update it when a retry reuses message_id."""
    payload = {
        "cr365_context_id": context_id,
        "cr365_message_id": message_id,
        "cr365_spark_state": spark_state,
        "cr365_spark_response": spark_response,
        "cr365_is_read": IS_READ_YES if is_read else IS_READ_NO,
    }
    existing = get_message_by_id(message_id)
    with httpx.Client(timeout=15) as client:
        if existing:
            record_id = existing.get("cr365_spark_messagesid", "")
            if not record_id:
                raise RuntimeError(
                    "Existing Spark message has no cr365_spark_messagesid"
                )
            resp = client.patch(
                f"{_api_url(MESSAGES_TABLE)}({record_id})",
                json=payload,
                headers=_headers(),
            )
            resp.raise_for_status()
            if resp.content:
                return resp.json()
            return payload

        resp = client.post(
            _api_url(MESSAGES_TABLE),
            json=payload,
            headers=_headers(),
        )
        resp.raise_for_status()
        return resp.json()


def get_oldest_unread_message(context_id: str) -> dict:
    filter_query = (
        f"?$filter=cr365_context_id eq '{context_id}' and cr365_is_read eq {IS_READ_NO}"
        f"&$orderby=createdon asc&$top=1"
    )
    with httpx.Client(timeout=15) as client:
        resp = client.get(
            _api_url(MESSAGES_TABLE) + filter_query,
            headers=_headers(),
        )
        resp.raise_for_status()
        data = resp.json()

    records = data.get("value", [])
    if not records:
        return None
    return records[0]


def mark_message_read(record_id: str) -> bool:
    with httpx.Client(timeout=15) as client:
        resp = client.patch(
            f"{_api_url(MESSAGES_TABLE)}({record_id})",
            json={"cr365_is_read": IS_READ_YES},
            headers=_headers(),
        )
        resp.raise_for_status()
    return True
