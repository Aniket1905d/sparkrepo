import hashlib
import json
import logging
import os
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Tuple

import azure.functions as func

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sparkA2A.config import (
    INCIDENT_DEFAULT_CONTACT_TYPE,
    INCIDENT_DEFAULT_IMPACT,
    INCIDENT_DEFAULT_TYPE,
    INCIDENT_DEFAULT_URGENCY,
    INCIDENT_ENVIRONMENT,
)
from sparkA2A.dataverse_client import (
    get_latest_ticket_request_conversation_by_upn,
    get_message_by_id,
    upsert_message,
)
from sparkA2A.escalation import (
    SPARK_ESCALATION_RECEIVED_STATE,
    extract_escalation_context_id,
    normalize_escalation_payload,
    populated_escalation_fields,
    unresolved_escalation_fields,
)
from sparkA2A.incident_client import (
    IncidentApiError,
    IncidentConfigurationError,
    create_incident,
    extract_ticket_details,
    list_active_incidents,
    update_incident,
)
from sparkA2A.incident_matcher import IncidentMatchError, match_existing_incident
from sparkA2A.oauth_server import validate_token


logger = logging.getLogger(__name__)


def _validate_oauth_token(req: func.HttpRequest) -> bool:
    auth_header = req.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return False
    token = auth_header[7:].strip()
    return bool(token and validate_token(token))


def _json_response(payload: dict, status_code: int) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps(payload),
        status_code=status_code,
        mimetype="application/json",
        headers={"Cache-Control": "no-store"},
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _build_escalation_event_id(
    context_id: str,
    escalation_payload: Mapping[str, str],
) -> str:
    """Return a deterministic ID for one Spark escalation.

    Nexthink can retry the same API call. The resolved Spark context is the
    primary key. If it is unavailable, the stable caller and escalation
    details are used so a retry does not create a second incident.
    """
    if context_id:
        source = f"context:{context_id}"
    else:
        source = json.dumps(
            {
                "caller_id": _text(escalation_payload.get("caller_id")),
                "work_notes": _text(escalation_payload.get("work_notes")),
                "category": _text(escalation_payload.get("category")),
                "subcategory": _text(escalation_payload.get("subcategory")),
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:32]
    return f"spark-escalation-{digest}"


def _short_description(payload: Mapping[str, str]) -> str:
    supplied = _text(payload.get("short_description"))
    if supplied:
        return supplied[:160]

    category = _text(payload.get("category"))
    subcategory = _text(payload.get("subcategory"))
    classification = " / ".join(value for value in (category, subcategory) if value)
    if classification:
        return f"Spark escalation - {classification}"[:160]

    first_line = _text(payload.get("work_notes")).splitlines()[0]
    return first_line[:160] or "Spark support escalation"


def _incident_correlation_id(event_id: str) -> str:
    """Return the stable event identity as the API's required 36-char UUID."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, _text(event_id)))


def _build_create_payload(
    payload: Mapping[str, str],
    correlation_id: str,
) -> dict:
    """Map Spark escalation data to the validated APIgee create contract."""
    caller_id = _text(payload.get("caller_id"))
    work_notes = _text(payload.get("work_notes"))

    return {
        "businessService": _text(payload.get("business_service")),
        "callerId": caller_id,
        "contactType": _text(payload.get("contact_type"))
        or INCIDENT_DEFAULT_CONTACT_TYPE,
        "impact": INCIDENT_DEFAULT_IMPACT,
        "urgency": INCIDENT_DEFAULT_URGENCY,
        "shortDescription": _short_description(payload),
        # Gayathri confirmed that Spark work_notes are the useful escalation
        # diagnostic and must become the incident description on creation.
        "description": work_notes,
        "incidentType": INCIDENT_DEFAULT_TYPE,
        "correlationId": _incident_correlation_id(correlation_id),
        "affectedUser": caller_id,
        "configurationItem": _text(payload.get("cmdb_ci")),
        "serviceOffering": "",
    }


def _ticket_from_audit(record: Optional[Mapping[str, Any]]) -> Tuple[str, str, str]:
    """Read a previously completed ticket result from a Dataverse audit row."""
    if not record:
        return "", "", ""
    raw = record.get("cr365_spark_response", "")
    try:
        event = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return "", "", ""
    if not isinstance(event, dict) or event.get("status") != "SUCCEEDED":
        return "", "", ""
    ticket_id = _text(event.get("ticketId"))
    ticket_number = _text(event.get("ticketNumber"))
    action = _text(event.get("action")) or "reused"
    return ticket_id, ticket_number, action


def _build_audit(
    *,
    request_id: str,
    event_id: str,
    payload: Mapping[str, str],
    context_id: str,
    correlation_source: str,
    unresolved_fields: list,
    status: str,
    action: str = "",
    ticket_id: str = "",
    ticket_number: str = "",
    error_code: str = "",
    incident_diagnostic: Optional[Mapping[str, Any]] = None,
    match_result: Optional[Mapping[str, Any]] = None,
) -> dict:
    audit = {
        "event": "spark_escalation_received",
        "requestId": request_id,
        "idempotencyKey": event_id,
        "status": status,
        "action": action or None,
        "ticketId": ticket_id or None,
        "ticketNumber": ticket_number or None,
        "correlated": bool(context_id),
        "correlationId": context_id or None,
        "correlationSource": correlation_source or None,
        "receivedAtUtc": _utc_now(),
        "payload": dict(payload),
        "unresolvedPlaceholderFields": unresolved_fields,
        "errorCode": error_code or None,
    }
    if incident_diagnostic:
        audit["incidentDiagnostic"] = dict(incident_diagnostic)
    if match_result is not None:
        audit["duplicateMatch"] = {
            "matched": bool(match_result.get("matched")),
            "ambiguous": bool(match_result.get("ambiguous")),
            "confidence": match_result.get("confidence", 0.0),
            "reason": _text(match_result.get("reason"))[:500],
        }
    return audit


def _store_audit(
    *,
    context_id: str,
    event_id: str,
    audit: Mapping[str, Any],
) -> None:
    upsert_message(
        context_id=context_id or event_id,
        message_id=event_id,
        spark_state=SPARK_ESCALATION_RECEIVED_STATE,
        spark_response=json.dumps(
            audit,
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        is_read=True,
    )


def _success_response(
    *,
    request_id: str,
    event_id: str,
    ticket_id: str,
    ticket_number: str,
    action: str,
    context_id: str,
    correlation_source: str,
    duplicate_request: bool = False,
) -> func.HttpResponse:
    # Nexthink supports the top-level fields. The nested result preserves the
    # output paths already configured in the Nexthink API Call definition.
    return _json_response(
        {
            "received": True,
            "requestId": request_id,
            "ticketId": ticket_id,
            "ticketNumber": ticket_number,
            "result": {
                "sys_id": ticket_id,
                "ticket_number": ticket_number,
            },
            "action": action,
            "ticketCreated": action == "created",
            "ticketUpdated": action == "updated",
            "duplicateRequest": duplicate_request,
            "dataverseMessageId": event_id,
            "correlated": bool(context_id),
            "correlationId": context_id or None,
            "correlationSource": correlation_source or None,
            "idempotencyKey": event_id,
        },
        200,
    )


def main(req: func.HttpRequest) -> func.HttpResponse:
    request_id = str(uuid.uuid4())

    if not _validate_oauth_token(req):
        logger.warning("[SparkEscalation] Unauthorized request: request_id=%s", request_id)
        return _json_response({"error": "Unauthorized", "requestId": request_id}, 401)

    try:
        body = req.get_json()
    except ValueError:
        return _json_response(
            {"error": "Invalid JSON body", "requestId": request_id},
            400,
        )
    if not isinstance(body, dict):
        return _json_response(
            {"error": "JSON body must be an object", "requestId": request_id},
            400,
        )

    payload = normalize_escalation_payload(body)
    unresolved_fields = unresolved_escalation_fields(body)
    received_fields = populated_escalation_fields(payload)
    caller_id = _text(payload.get("caller_id"))
    work_notes = _text(payload.get("work_notes"))

    if not caller_id or not work_notes:
        missing = [
            name
            for name, value in (("caller_id", caller_id), ("work_notes", work_notes))
            if not value
        ]
        logger.warning(
            "[SparkEscalation] Required fields missing: request_id=%s, fields=%s",
            request_id,
            ",".join(missing),
        )
        return _json_response(
            {
                "error": "Required escalation fields are missing",
                "requestId": request_id,
                "missingFields": missing,
                "receivedFields": received_fields,
            },
            422,
        )

    context_id = extract_escalation_context_id(body)
    correlation_source = "payload" if context_id else ""
    if not context_id:
        try:
            conversation = get_latest_ticket_request_conversation_by_upn(caller_id)
        except Exception as exc:
            logger.error(
                "[SparkEscalation] Conversation correlation failed: "
                "request_id=%s, error_type=%s",
                request_id,
                type(exc).__name__,
            )
            return _json_response(
                {
                    "error": "Unable to correlate the Spark conversation",
                    "requestId": request_id,
                },
                503,
            )
        if conversation:
            context_id = _text(conversation.get("cr365_context_id"))
            if context_id:
                correlation_source = "caller_id_ticket_request"

    event_id = _build_escalation_event_id(context_id, payload)

    # Return an already completed result on a Nexthink retry. Only real
    # ServiceNow results are reused; failed attempts are allowed to run again.
    try:
        existing_audit = get_message_by_id(event_id)
        old_ticket_id, old_ticket_number, old_action = _ticket_from_audit(existing_audit)
    except Exception as exc:
        logger.error(
            "[SparkEscalation] Idempotency lookup failed: request_id=%s, "
            "error_type=%s",
            request_id,
            type(exc).__name__,
        )
        return _json_response(
            {"error": "Unable to verify escalation state", "requestId": request_id},
            503,
        )
    if old_ticket_id and old_ticket_number:
        return _success_response(
            request_id=request_id,
            event_id=event_id,
            ticket_id=old_ticket_id,
            ticket_number=old_ticket_number,
            action=old_action,
            context_id=context_id,
            correlation_source=correlation_source,
            duplicate_request=True,
        )

    match_result = None
    action = ""
    ticket_id = ""
    ticket_number = ""
    error_code = ""
    incident_diagnostic = None

    try:
        active_incidents = list_active_incidents(caller_id)
        match_result = match_existing_incident(work_notes, active_incidents)
        if match_result.get("matched"):
            incident = match_result["incident"]
            ticket_id = _text(incident.get("sys_id"))
            ticket_number = _text(incident.get("number"))
            if not ticket_id or not ticket_number:
                raise IncidentApiError("Matched incident has incomplete ticket details")
            update_incident(ticket_id, work_notes)
            action = "updated"
        else:
            create_result = create_incident(
                _build_create_payload(payload, correlation_id=event_id)
            )
            ticket_id, ticket_number = extract_ticket_details(create_result)
            if not ticket_id or not ticket_number:
                raise IncidentApiError(
                    "Incident API creation response has no ticket ID or number"
                )
            action = "created"
    except IncidentConfigurationError:
        error_code = "INCIDENT_CONFIGURATION_ERROR"
    except IncidentMatchError:
        # If AI comparison fails while active incidents exist, do not create a
        # possible duplicate. The caller can retry after the model recovers.
        error_code = "INCIDENT_MATCHING_ERROR"
    except IncidentApiError as exc:
        error_code = "INCIDENT_API_ERROR"
        incident_diagnostic = exc.diagnostic()
    except Exception as exc:
        error_code = "UNEXPECTED_ESCALATION_ERROR"
        logger.exception(
            "[SparkEscalation] Unexpected escalation failure: request_id=%s, "
            "error_type=%s",
            request_id,
            type(exc).__name__,
        )

    status = "SUCCEEDED" if ticket_id and ticket_number and action else "FAILED"
    audit = _build_audit(
        request_id=request_id,
        event_id=event_id,
        payload=payload,
        context_id=context_id,
        correlation_source=correlation_source,
        unresolved_fields=unresolved_fields,
        status=status,
        action=action,
        ticket_id=ticket_id,
        ticket_number=ticket_number,
        error_code=error_code,
        incident_diagnostic=incident_diagnostic,
        match_result=match_result,
    )
    try:
        _store_audit(context_id=context_id, event_id=event_id, audit=audit)
    except Exception as exc:
        logger.error(
            "[SparkEscalation] Dataverse audit write failed: request_id=%s, "
            "status=%s, error_type=%s",
            request_id,
            status,
            type(exc).__name__,
        )
        if status != "SUCCEEDED":
            return _json_response(
                {"error": "Escalation failed", "requestId": request_id},
                502,
            )
        # Do not hide a successfully created/updated ticket merely because the
        # non-transactional audit write failed.

    if status != "SUCCEEDED":
        logger.error(
            "[SparkEscalation] Escalation failed: request_id=%s, error_code=%s",
            request_id,
            error_code,
        )
        response_body = {
            "error": "Unable to create or update the incident",
            "errorCode": error_code,
            "requestId": request_id,
        }
        # The Test environment returns bounded downstream diagnostics so the
        # integration can be validated without Azure log access. Credentials,
        # tokens, and request headers are never included.
        if incident_diagnostic and INCIDENT_ENVIRONMENT == "tst":
            response_body["diagnostic"] = incident_diagnostic
        return _json_response(response_body, 502)

    logger.info(
        "[SparkEscalation] Escalation succeeded: request_id=%s, action=%s, "
        "ticket_number=%s, correlated=%s",
        request_id,
        action,
        ticket_number,
        bool(context_id),
    )
    return _success_response(
        request_id=request_id,
        event_id=event_id,
        ticket_id=ticket_id,
        ticket_number=ticket_number,
        action=action,
        context_id=context_id,
        correlation_source=correlation_source,
    )
