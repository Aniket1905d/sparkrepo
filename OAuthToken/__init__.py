import json
import logging
import azure.functions as func

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sparkA2A.oauth_server import generate_token, validate_credentials

logger = logging.getLogger(__name__)


def main(req: func.HttpRequest) -> func.HttpResponse:
    content_type = req.headers.get("Content-Type", "")

    # Parse form-encoded body (standard OAuth2 token request)
    if "application/x-www-form-urlencoded" in content_type:
        from urllib.parse import parse_qs, unquote_plus
        parsed = parse_qs(req.get_body().decode(), keep_blank_values=True)
        body = {k: v[0] for k, v in parsed.items()}
    else:
        try:
            body = req.get_json()
        except ValueError:
            body = {}

    grant_type = body.get("grant_type", "")
    client_id = body.get("client_id", "")
    client_secret = body.get("client_secret", "")
    scope = body.get("scope", "")

    # Also support client credentials in Basic Auth header
    if not client_id or not client_secret:
        auth_header = req.headers.get("Authorization", "")
        if auth_header.startswith("Basic "):
            import base64
            decoded = base64.b64decode(auth_header[6:]).decode("utf-8")
            if ":" in decoded:
                client_id, client_secret = decoded.split(":", 1)

    if grant_type != "client_credentials":
        return func.HttpResponse(
            json.dumps({"error": "unsupported_grant_type"}),
            status_code=400,
            mimetype="application/json",
        )

    if not validate_credentials(client_id, client_secret):
        logger.warning(f"[OAuthToken] Invalid credentials: client_id={client_id}")
        return func.HttpResponse(
            json.dumps({"error": "invalid_client"}),
            status_code=401,
            mimetype="application/json",
        )

    token_response = generate_token(client_id, scope)
    logger.info(f"[OAuthToken] Token issued to client_id={client_id}, scope={scope}")

    return func.HttpResponse(
        json.dumps(token_response),
        status_code=200,
        mimetype="application/json",
        headers={"Cache-Control": "no-store"},
    )
