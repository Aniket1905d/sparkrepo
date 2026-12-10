import os

# Spark API
SPARK_API_URL = "https://philips-prod.api.eu.nexthink.cloud/api/spark/a2a/v1/message:send"
SPARK_TOKEN_URL = "https://philips-prod.api.eu.nexthink.cloud/api/v1/token"
SPARK_CLIENT_ID = os.environ.get("SPARK_CLIENT_ID", "")
SPARK_CLIENT_SECRET = os.environ.get("SPARK_CLIENT_SECRET", "")

# Dataverse
DATAVERSE_URL = "https://dexconvai-dev.crm4.dynamics.com"
DATAVERSE_TOKEN_URL = "https://login.microsoftonline.com/1a407a2d-7675-4d17-8692-b3ac285306e4/oauth2/v2.0/token"
DATAVERSE_OAUTH_PAYLOAD = os.environ.get("DATAVERSE_OAUTH_PAYLOAD", "")
CONVERSATIONS_TABLE = "cr365_spark_conversationses"
MESSAGES_TABLE = "cr365_spark_messageses"

# Webhook
WEBHOOK_URL = "https://itgs-ux-2022-gpt-it.azurewebsites.net/api/SparkWebhook"
WEBHOOK_OAUTH_CLIENT_ID = os.environ.get("WEBHOOK_OAUTH_CLIENT_ID", "")
WEBHOOK_OAUTH_CLIENT_SECRET = os.environ.get("WEBHOOK_OAUTH_CLIENT_SECRET", "")

# Dataverse Choice field values for cr365_is_read
IS_READ_YES = 820670000
IS_READ_NO = 820670001

# Dataverse Choice field values for cr365_status
STATUS_ACTIVE = 820670001
STATUS_COMPLETED = 820670002

# Philips Incident Management API (ServiceNow facade)
AZURE_TENANT_ID = "1a407a2d-7675-4d17-8692-b3ac285306e4"
INCIDENT_TOKEN_URL = (
    f"https://login.microsoftonline.com/{AZURE_TENANT_ID}/oauth2/v2.0/token"
)
INCIDENT_CLIENT_ID = os.environ.get("INCIDENT_CLIENT_ID", "")
INCIDENT_CLIENT_SECRET = os.environ.get("INCIDENT_CLIENT_SECRET", "")
INCIDENT_SCOPE = "api://philips-incidentmanagement-api-nonprod/.default"
INCIDENT_ENVIRONMENT = "tst"
INCIDENT_API_URL = (
    f"https://{INCIDENT_ENVIRONMENT}.api.itaap.philips.com/"
    "philips-incidentmanagement-api/api/incident"
)
INCIDENT_TIMEOUT_SECONDS = 30
INCIDENT_MATCH_LIMIT = 10
INCIDENT_MATCH_THRESHOLD = 0.90
INCIDENT_DEFAULT_IMPACT = "low"
INCIDENT_DEFAULT_URGENCY = "low"
INCIDENT_DEFAULT_CONTACT_TYPE = "chat"
INCIDENT_DEFAULT_TYPE = "incident"

# Philips model-serving API. This intentionally uses the existing FinOps
# credential app settings and the same fixed non-production model endpoint.
AZURE_TOKEN_URL = (
    f"https://login.microsoftonline.com/{AZURE_TENANT_ID}/oauth2/v2.0/token"
)
AZURE_TOKEN_SCOPE = "api://philips-ai-model-serving-api-non-prod/.default"
AZURE_CLIENT_ID = os.environ.get("AZURE_CLIENT_ID", "")
AZURE_CLIENT_SECRET = os.environ.get("AZURE_CLIENT_SECRET", "")
AZURE_LLM_ENDPOINT = (
    "https://tst.api.itaap.philips.com/philips-ai-modelserving-api/v1/ai/"
)
AZURE_LLM_DEPLOYMENT = "gpt-4o"
AZURE_LLM_API_VERSION = "2024-02-01"
