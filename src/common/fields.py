from enum import StrEnum

# FIELDS
ERROR_FIELD = "error"
MESSAGE_FIELD = "message"
TOKEN_TYPE_FIELD = "token_type"
EXPIRES_IN_FIELD = "expires_in"
SCOPE_FIELD = "scope"
USER_AGENT_FIELD = "user_agent"
USER_ID_FIELD = "user_id"
GRANT_TYPE_FIELD = "grant_type"
CLIENT_ID_FIELD = "client_id"
TOKEN_PAYLOAD_FIELD = "token_payload"

# AUTH FIELDS
GRANT_TYPE_CLIENT_CREDENTIALS = "client_credentials"
GRANT_TYPE_PASSWORD = "password"
CLIENT_ID_BOT = "bot"
SCOPE_BOT = "bot"
SCOPE_ADMIN = "admin"
SUBJECT_BOT = "bot"
SUBJECT_ADMIN = "admin"
AUDIENCE_INTERNAL_API = "zanuda-internal-api"
ISSUER_AUTH_SERVICE = "zanuda-auth-service"

# VAULT BUNDLES
VAULT_SECRET_BUNDLE = "vault"
WRONG_SECRET_BUNDLE = "wrong"
NO_VAULT_SECRET_BUNDLE = "no_vault"

# NOTES FIELDS
NOTE_IDS_FIELD = "note_ids"
SPACE_ID_FIELD = "space_id"
NOTES_FIELD = "notes"
CAN_READ_FIELD = "can_read"
CAN_EDIT_FIELD = "can_edit"

# Поля запросов и ответов для синхронизации ресурсов и проверки прав.
REQUEST_ID_FIELD = "request_id"
SUBJECT_FIELD = "subject"
ACTION_FIELD = "action"
RESOURCE_FIELD = "resource"
TYPE_FIELD = "type"
ID_FIELD = "id"
NAME_FIELD = "name"
ATTRIBUTES_FIELD = "attributes"
OPTIONS_FIELD = "options"
INCLUDE_REASONS_FIELD = "include_reasons"
CONSISTENCY_FIELD = "consistency"
SPACE_TYPE_FIELD = "space_type"
FIELD_MASK_FIELD = "field_mask"
ROLE_FIELD = "role"
TELEGRAM_USER_ID_FIELD = "telegram_user_id"
DECISION_ID_FIELD = "decision_id"
CHECKS_FIELD = "checks"
RESULTS_FIELD = "results"
CHECK_ID_FIELD = "check_id"
RESULT_FIELD = "result"
ALLOW_FIELD = "allow"
REASONS_FIELD = "reasons"
META_FIELD = "meta"
POLICY_VERSION_FIELD = "policy_version"
AUTHORIZATION_MODEL_ID_FIELD = "authorization_model_id"
TITLE_FIELD = "title"

ACTION_ATTRIBUTES_PATH = f"{ACTION_FIELD}.{ATTRIBUTES_FIELD}"
RESOURCE_ATTRIBUTES_PATH = f"{RESOURCE_FIELD}.{ATTRIBUTES_FIELD}"
ACTION_NAME_PATH = f"{ACTION_FIELD}.{NAME_FIELD}"
RESOURCE_SPACE_ID_PATH = f"{RESOURCE_FIELD}.{ATTRIBUTES_FIELD}.{SPACE_ID_FIELD}"
RESOURCE_SPACE_TYPE_PATH = f"{RESOURCE_FIELD}.{ATTRIBUTES_FIELD}.{SPACE_TYPE_FIELD}"
ACTION_FIELD_MASK_PATH = f"{ACTION_FIELD}.{ATTRIBUTES_FIELD}.{FIELD_MASK_FIELD}"
ACTION_ROLE_PATH = f"{ACTION_FIELD}.{ATTRIBUTES_FIELD}.{ROLE_FIELD}"
SUBJECT_TELEGRAM_ID_PATH = f"{SUBJECT_FIELD}.{ATTRIBUTES_FIELD}.{TELEGRAM_USER_ID_FIELD}"

# UPDATE RESOURCE FIELDS
NOTES_SERVICE_NAME = "notes-service"
class ResourceType(StrEnum):
    NOTE = "note"
    REMINDER = "reminder"
    SPACE = "space"
    USER = "user"

class Relation(StrEnum):
    OWNER = "owner"
    SPACE = "space"

class Operation(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"

class ChangeType(StrEnum):
    RESOURCE_ADDED = "resource_added"
    RESOURCE_REMOVED = "resource_removed"
    RESOURCE_MOVED = "resource_moved"
    MEMBERSHIP_ADDED = "membership_added"
    MEMBERSHIP_REMOVED = "membership_removed"
    MEMBERSHIP_CHANGED = "membership_changed"

# Допустимые change_type: явные списки, чтобы ловить появление новых значений в API.
NOTE_AND_REMINDER_CHANGE_TYPES = (
    ChangeType.RESOURCE_ADDED,
    ChangeType.RESOURCE_REMOVED,
    ChangeType.RESOURCE_MOVED,
)
SPACE_CHANGE_TYPES = (
    ChangeType.RESOURCE_ADDED,
    ChangeType.RESOURCE_REMOVED,
    ChangeType.MEMBERSHIP_CHANGED,
    ChangeType.MEMBERSHIP_ADDED,
    ChangeType.MEMBERSHIP_REMOVED,
)

class Status(StrEnum):
    COMPLETED = "completed"
    ERROR = "error"

class OperationResult(StrEnum):
    APPLIED = "applied"
    FAILED = "failed"

class EventType(StrEnum):
    NOTE_CREATED = "NOTE_CREATED"
    NOTE_UPDATED = "NOTE_UPDATED"
    NOTE_DELETED = "NOTE_DELETED"
    REMINDER_CREATED = "REMINDER_CREATED"
    REMINDER_UPDATED = "REMINDER_UPDATED"
    REMINDER_DELETED = "REMINDER_DELETED"
    SPACE_CREATED = "SPACE_CREATED"
    SPACE_UPDATED = "SPACE_UPDATED"
    SPACE_DELETED = "SPACE_DELETED"
