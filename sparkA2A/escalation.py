import re
from collections.abc import Mapping
from typing import Any, Dict


TASK_STATE_COMPLETED = "TASK_STATE_COMPLETED"
SPARK_ESCALATION_RECEIVED_STATE = "SPARK_ESCALATION_RECEIVED"

ESCALATION_CONTEXT_ID_ALIASES = (
    "correlation_id",
    "correlationId",
    "conversation_id",
    "conversationId",
    "context_id",
    "contextId",
)

ESCALATION_FIELDS = (
    "assignment_group",
    "caller_id",
    "work_notes",
    "short_description",
    "contact_type",
    "description",
    "cmdb_ci",
    "category",
    "subcategory",
    # Optional forward-compatible field. It is not currently available in the
    # Nexthink escalation mapping, but accepting it avoids another code change
    # if Spark exposes it later.
    "business_service",
)

FIELD_ALIASES = {
    "assignment_group": ("assignment_group", "assignmentGroup"),
    "caller_id": ("caller_id", "callerId"),
    "work_notes": ("work_notes", "workNotes"),
    "short_description": ("short_description", "shortDescription"),
    "contact_type": ("contact_type", "contactType"),
    "description": ("description",),
    "cmdb_ci": ("cmdb_ci", "cmdbCi", "config_item", "configItem"),
    "category": ("category",),
    "subcategory": ("subcategory", "sub_category", "subCategory"),
    "business_service": ("business_service", "businessService"),
}

_UNRESOLVED_PLACEHOLDER = re.compile(r"^\s*\{\{[^{}]+\}\}\s*$")


def _normalize_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _string_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def is_unresolved_placeholder(value: Any) -> bool:
    return bool(_UNRESOLVED_PLACEHOLDER.fullmatch(_string_value(value)))


def extract_escalation_context_id(body: Mapping) -> str:
    """Return a reliable conversation identifier when Nexthink provides one."""
    normalized_body = {_normalize_key(key): value for key, value in body.items()}
    for alias in ESCALATION_CONTEXT_ID_ALIASES:
        text = _string_value(normalized_body.get(_normalize_key(alias)))
        if text and not is_unresolved_placeholder(text):
            return text
    return ""


def normalize_escalation_payload(body: Mapping) -> Dict[str, str]:
    """Normalize the documented Nexthink escalation request fields.

    Literal values such as ``{{callerId}}`` mean that Nexthink did not resolve
    that API Call parameter. They are deliberately treated as missing instead
    of being passed into BlueBot or counted as useful data.
    """
    normalized_body = {_normalize_key(key): value for key, value in body.items()}
    payload = {field: "" for field in ESCALATION_FIELDS}

    for field, aliases in FIELD_ALIASES.items():
        for alias in aliases:
            value = normalized_body.get(_normalize_key(alias))
            text = _string_value(value)
            if not text or is_unresolved_placeholder(text):
                continue
            payload[field] = text
            break

    return payload


def populated_escalation_fields(payload: Mapping) -> list[str]:
    return [
        field
        for field in ESCALATION_FIELDS
        if _string_value(payload.get(field))
        and not is_unresolved_placeholder(payload.get(field))
    ]


def unresolved_escalation_fields(body: Mapping) -> list[str]:
    normalized_body = {_normalize_key(key): value for key, value in body.items()}
    unresolved = []
    for field, aliases in FIELD_ALIASES.items():
        if any(
            is_unresolved_placeholder(normalized_body.get(_normalize_key(alias)))
            for alias in aliases
        ):
            unresolved.append(field)
    return unresolved
