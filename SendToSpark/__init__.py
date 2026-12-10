import json
import logging
import uuid
import azure.functions as func

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sparkA2A.spark_client import send_to_spark
from sparkA2A.dataverse_client import (
    create_conversation,
    insert_message,
    update_conversation,
)

logger = logging.getLogger(__name__)

USER_MESSAGE_STATE = "USER_MESSAGE"


def main(req: func.HttpRequest) -> func.HttpResponse:
    try:
        body = req.get_json()
    except ValueError:
        return func.HttpResponse(
            json.dumps({"error": "Invalid JSON body"}),
            status_code=400,
            mimetype="application/json",
        )

    if not isinstance(body, dict):
        return func.HttpResponse(
            json.dumps({"error": "JSON body must be an object"}),
            status_code=400,
            mimetype="application/json",
        )

    upn = body.get("upn", "")
    user_uid = body.get("user_uid", "")
    question = body.get("question", "")
    context_id = body.get("context_id")

    if not upn or not user_uid or not question:
        return func.HttpResponse(
            json.dumps({"error": "upn, user_uid, and question are required"}),
            status_code=400,
            mimetype="application/json",
        )

    logger.info(f"[SendToSpark] upn={upn}, context_id={context_id or 'NEW'}")

    user_message_id = f"bluebot-user-{uuid.uuid4()}"

    try:
        spark_response = send_to_spark(
            user_uid=user_uid,
            upn=upn,
            question=question,
            context_id=context_id,
            message_id=user_message_id,
        )
    except Exception as exc:
        logger.error(f"[SendToSpark] Spark API call failed: {exc}")
        return func.HttpResponse(
            json.dumps({"error": f"Failed to reach Spark: {exc}"}),
            status_code=502,
            mimetype="application/json",
        )

    returned_context_id = spark_response.get("task", {}).get("contextId", "")

    if not returned_context_id:
        return func.HttpResponse(
            json.dumps({"error": "No contextId returned from Spark"}),
            status_code=502,
            mimetype="application/json",
        )

    try:
        if context_id:
            update_conversation(context_id, status="ACTIVE")
        else:
            create_conversation(
                context_id=returned_context_id,
                upn=upn,
                user_uid=user_uid,
            )

        insert_message(
            context_id=returned_context_id,
            message_id=user_message_id,
            spark_state=USER_MESSAGE_STATE,
            spark_response=question,
            is_read=True,
        )
    except Exception as exc:
        logger.error(f"[SendToSpark] Dataverse write failed: {exc}")
        return func.HttpResponse(
            json.dumps({"error": f"Dataverse write failed: {exc}"}),
            status_code=500,
            mimetype="application/json",
        )

    logger.info(f"[SendToSpark] Success: context_id={returned_context_id}")

    return func.HttpResponse(
        json.dumps({
            "context_id": returned_context_id,
            "status": "waiting",
        }),
        status_code=200,
        mimetype="application/json",
    )
