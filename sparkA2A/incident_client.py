import json
import logging
import threading
import time
from typing import Any, Mapping

import httpx

from sparkA2A.config import (
    INCIDENT_API_URL,
    INCIDENT_CLIENT_ID,
    INCIDENT_CLIENT_SECRET,
    INCIDENT_MATCH_LIMIT,
    INCIDENT_SCOPE,
    INCIDENT_TIMEOUT_SECONDS,
    INCIDENT_TOKEN_URL,
)


logger = logging.getLogger(__name__)

_token_cache = {"access_token": None, "expires_at": 0.0}
_token_lock = threading.Lock()
_TOKEN_REFRESH_BUFFER_SECONDS = 300


class IncidentConfigurationError(RuntimeError):
    pass


class IncidentApiError(RuntimeError):
    """Incident integration failure with safe, non-secret diagnostics."""

    def __init__(
        self,
        message: str,
        *,
        operation: str = "",
        status_code: int | None = None,
        downstream_error: str = "",
    ) -> None:
        super().__init__(message)
        self.operation = str(operation or "").upper()
        self.status_code = status_code
        self.downstream_error = str(downstream_error or "")[:1000]

    def diagnostic(self) -> dict:
        return {
            "operation": self.operation or None,
            "statusCode": self.status_code,
            "downstreamError": self.downstream_error or None,
        }


def _safe_error_body(response: httpx.Response | None) -> str:
    """Return a bounded downstream error without request headers or tokens."""
    if response is None:
        return ""
    try:
        body = response.json()
        text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    except ValueError:
        text = response.text
    return " ".join(str(text or "").split())[:1000]


def _require_configuration() -> None:
    if not INCIDENT_API_URL:
        raise IncidentConfigurationError("Incident API URL is not configured")
    if not INCIDENT_TOKEN_URL or not INCIDENT_SCOPE:
        raise IncidentConfigurationError(
            "INCIDENT_TOKEN_URL and INCIDENT_SCOPE are required"
        )
    if not INCIDENT_CLIENT_ID or not INCIDENT_CLIENT_SECRET:
        raise IncidentConfigurationError(
            "Incident API OAuth credentials are not configured"
        )


def _request_token() -> dict:
    _require_configuration()
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    response = None
    try:
        with httpx.Client(timeout=INCIDENT_TIMEOUT_SECONDS) as client:
            response = client.post(
                INCIDENT_TOKEN_URL,
                data={
                    "grant_type": "client_credentials",
                    "client_id": INCIDENT_CLIENT_ID,
                    "client_secret": INCIDENT_CLIENT_SECRET,
                    "scope": INCIDENT_SCOPE,
                },
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        logger.error(
            "[incident_client] OAuth request failed: status=%s, error_type=%s",
            status,
            type(exc).__name__,
        )
        raise IncidentApiError(
            "Unable to authenticate to the incident API",
            operation="OAUTH",
            status_code=status,
            downstream_error=_safe_error_body(getattr(exc, "response", response)),
        ) from exc

    if not data.get("access_token"):
        raise IncidentApiError(
            "Incident API token response has no access_token",
            operation="OAUTH",
            status_code=response.status_code if response is not None else None,
        )
    return data


def _get_token(force_refresh: bool = False) -> str:
    now = time.time()
    if (
        not force_refresh
        and _token_cache["access_token"]
        and now < _token_cache["expires_at"] - _TOKEN_REFRESH_BUFFER_SECONDS
    ):
        return _token_cache["access_token"]

    with _token_lock:
        now = time.time()
        if (
            not force_refresh
            and _token_cache["access_token"]
            and now < _token_cache["expires_at"] - _TOKEN_REFRESH_BUFFER_SECONDS
        ):
            return _token_cache["access_token"]
        data = _request_token()
        _token_cache["access_token"] = data["access_token"]
        _token_cache["expires_at"] = now + int(data.get("expires_in", 3600))
        return _token_cache["access_token"]


def _request(
    method: str,
    *,
    params: Mapping[str, Any] | None = None,
    payload: Mapping[str, Any] | None = None,
) -> Any:
    _require_configuration()
    for attempt in range(2):
        token = _get_token(force_refresh=attempt == 1)
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        response = None
        try:
            with httpx.Client(timeout=INCIDENT_TIMEOUT_SECONDS) as client:
                response = client.request(
                    method,
                    INCIDENT_API_URL,
                    params=params,
                    json=payload,
                    headers=headers,
                )
            if response.status_code == 401 and attempt == 0:
                continue
            response.raise_for_status()
            if not response.content:
                return {}
            return response.json()
        except ValueError as exc:
            raise IncidentApiError(
                "Incident API returned a non-JSON response",
                operation=method,
                status_code=response.status_code if response is not None else None,
                downstream_error=_safe_error_body(response),
            ) from exc
        except httpx.HTTPError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            logger.error(
                "[incident_client] API request failed: method=%s, status=%s, "
                "error_type=%s",
                method,
                status,
                type(exc).__name__,
            )
            raise IncidentApiError(
                f"Incident API {method} request failed",
                operation=method,
                status_code=status,
                downstream_error=_safe_error_body(getattr(exc, "response", response)),
            ) from exc
    raise IncidentApiError("Incident API authentication failed")


def _result_rows(data: Any) -> list[dict]:
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if not isinstance(data, dict):
        return []
    result = data.get("result", data.get("value", []))
    if isinstance(result, list):
        return [item for item in result if isinstance(item, dict)]
    if isinstance(result, dict):
        return [result]
    return []


def _safe_query_value(value: str) -> str:
    # Prevent caller-controlled values from adding ServiceNow encoded-query
    # operators. Caller IDs are expected to be UPN/email values.
    return str(value or "").replace("^", "").replace("\r", "").replace("\n", "").strip()


def list_active_incidents(caller_id: str) -> list[dict]:
    caller = _safe_query_value(caller_id)
    if not caller:
        return []
    query = (
        f"active=true^u_business_user.email={caller}"
        "^stateIN1,2,3^ORDERBYDESCsys_updated_on"
    )
    data = _request(
        "GET",
        params={
            "sysparm_query": query,
            "sysparm_display_value": "true",
            "sysparm_exclude_reference_link": "true",
            "sysparm_fields": (
                "number,short_description,description,sys_id,incident_state,"
                "opened_by,assignment_group,priority,sys_updated_on,category,"
                "subcategory,correlation_id"
            ),
            "sysparm_limit": str(max(1, INCIDENT_MATCH_LIMIT)),
        },
    )
    return _result_rows(data)


def create_incident(payload: Mapping[str, Any]) -> Any:
    # The only automatic retry is after an HTTP 401 token refresh. Other POST
    # failures are returned to the caller to avoid an uncontrolled duplicate.
    return _request("POST", payload=payload)


def update_incident(sys_id: str, work_notes: str) -> Any:
    identifier = str(sys_id or "").strip()
    if not identifier:
        raise IncidentApiError("Cannot update an incident without sys_id")
    return _request(
        "PUT",
        params={"sysId": identifier},
        payload={"work_notes": work_notes},
    )


def extract_ticket_details(data: Any) -> tuple[str, str]:
    candidates = []
    if isinstance(data, dict):
        candidates.append(data)
        result = data.get("result")
        if isinstance(result, dict):
            candidates.append(result)
        elif isinstance(result, list):
            candidates.extend(item for item in result if isinstance(item, dict))
    elif isinstance(data, list):
        candidates.extend(item for item in data if isinstance(item, dict))

    for item in candidates:
        sys_id = str(
            item.get("sys_id")
            or item.get("sysId")
            or item.get("ticketId")
            or ""
        ).strip()
        number = str(
            item.get("number")
            or item.get("ticket_number")
            or item.get("ticketNumber")
            or item.get("body")
            or ""
        ).strip()
        if sys_id or number:
            return sys_id, number
    return "", ""
