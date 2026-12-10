import json
import logging
import azure.functions as func

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sparkA2A.dataverse_client import (
    get_oldest_unread_message,
    mark_message_read,
    update_conversation,
)
from sparkA2A.escalation import TASK_STATE_COMPLETED

logger = logging.getLogger(__name__)

def main(req: func.HttpRequest) -> func.HttpResponse:
    context_id = req.params.get("context_id")

    if not context_id:
        return func.HttpResponse(
            json.dumps({"error": "context_id query parameter is required"}),
            status_code=400,
            mimetype="application/json",
        )

    try:
        message = get_oldest_unread_message(context_id)
    except Exception as exc:
        logger.error(f"[GetResponse] Dataverse read failed: {exc}")
        return func.HttpResponse(
            json.dumps({"error": f"Dataverse read failed: {exc}"}),
            status_code=500,
            mimetype="application/json",
        )

    if not message:
        return func.HttpResponse(
            json.dumps({"status": "waiting"}),
            status_code=200,
            mimetype="application/json",
        )

    record_id = message.get("cr365_spark_messagesid", "")
    spark_state = message.get("cr365_spark_state", "")
    spark_response = message.get("cr365_spark_response", "")

    try:
        if record_id:
            mark_message_read(record_id)

        if spark_state == TASK_STATE_COMPLETED:
            update_conversation(context_id, status="COMPLETED")
    except Exception as exc:
        logger.error(f"[GetResponse] Dataverse update failed: {exc}")

    logger.info(f"[GetResponse] Returning message for context_id={context_id}, state={spark_state}")

    return func.HttpResponse(
        json.dumps({
            "status": "ready",
            "spark_response": spark_response,
            "spark_state": spark_state,
            "context_id": context_id,
        }),
        status_code=200,
        mimetype="application/json",
    )
