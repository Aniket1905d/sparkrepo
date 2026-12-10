import json
import logging
import azure.functions as func

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sparkA2A.dataverse_client import insert_message
from sparkA2A.oauth_server import validate_token

logger = logging.getLogger(__name__)


def _validate_oauth_token(req: func.HttpRequest) -> bool:
    auth_header = req.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return False

    token = auth_header[7:]
    payload = validate_token(token)
    if not payload:
        return False

    return True


def main(req: func.HttpRequest) -> func.HttpResponse:
    if not _validate_oauth_token(req):
        logger.warning("[SparkWebhook] Unauthorized request — invalid or missing token")
        return func.HttpResponse(
            json.dumps({"error": "Unauthorized"}),
            status_code=401,
            mimetype="application/json",
        )

    try:
        body = req.get_json()
    except ValueError:
        return func.HttpResponse(
            json.dumps({"error": "Invalid JSON"}),
            status_code=400,
            mimetype="application/json",
        )

    if not isinstance(body, dict):
        return func.HttpResponse(
            json.dumps({"error": "JSON body must be an object"}),
            status_code=400,
            mimetype="application/json",
        )

    status_update = body.get("statusUpdate", {})
    if not isinstance(status_update, dict):
        status_update = {}
    context_id = status_update.get("contextId", "")
    status_obj = status_update.get("status", {})
    if not isinstance(status_obj, dict):
        status_obj = {}
    spark_state = status_obj.get("state", "")
    message_obj = status_obj.get("message", {})
    if not isinstance(message_obj, dict):
        message_obj = {}
    message_id = message_obj.get("messageId", "")
    parts = message_obj.get("parts", [])
    if not isinstance(parts, list):
        parts = []
    first_part = parts[0] if parts and isinstance(parts[0], dict) else {}
    spark_response = first_part.get("text", "")
    if not isinstance(spark_response, str):
        spark_response = str(spark_response)

    if not context_id:
        logger.warning("[SparkWebhook] No contextId in payload")
        return func.HttpResponse(
            json.dumps({"error": "contextId is required"}),
            status_code=400,
            mimetype="application/json",
        )

    logger.info(
        f"[SparkWebhook] Received: context_id={context_id}, "
        f"state={spark_state}"
    )

    try:
        insert_message(
            context_id=context_id,
            message_id=message_id,
            spark_state=spark_state,
            spark_response=spark_response,
        )
    except Exception as exc:
        logger.error(f"[SparkWebhook] Dataverse write failed: {exc}")
        return func.HttpResponse(
            json.dumps({"error": "Failed to store message"}),
            status_code=500,
            mimetype="application/json",
        )

    return func.HttpResponse(
        json.dumps({"received": True}),
        status_code=200,
        mimetype="application/json",
    )
