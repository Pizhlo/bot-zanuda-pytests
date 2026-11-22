import httpx, pytest
from src.common import audit, fields, errors as common_errors


def login_failure(
    code: str,
    stage: str,
    message: str,
    cause: str,
    classification: tuple[audit.Kind, audit.Level] = (
        audit.Kind.DOMAIN,
        audit.Level.ERROR,
    ),
) -> audit.AuditMessage:
    """Описывает причину отказа во входе, которую сервис должен сохранить в аудите.

    При неверном секрете и при отсутствии секрета в Vault клиент получает одинаковый ответ
    401 Unauthorized. Разные коды и причины в аудите позволяют отличить эти случаи.
    """
    return audit.AuditMessage(
        service_name=audit.AUTH_SERVICE_NAME,
        operation=audit.Operation.AUTH_SERVICE_LOGIN,
        status=audit.Status.FAILED,
        level=classification[1],
        kind=classification[0],
        error_code=code,
        message=message,
        cause=cause,
        context={"stage": stage, "user_agent": audit.TEST_USER_AGENT},
    )


def login_parameters(
    event: audit.AuditMessage, body: dict[str, str]
) -> audit.AuditMessage:
    """Задаёт ожидаемые параметры запроса и указывает, когда сервис уже проверил секрет.

    Клиент сам передаёт client_id. В этих сценариях сервис может подтвердить его в поле
    caller только при успешном входе или при отказе из-за недопустимого scope.
    """
    context = dict(event.context or {})
    for key in (fields.CLIENT_ID_FIELD, fields.GRANT_TYPE_FIELD, fields.SCOPE_FIELD):
        context[key] = body.get(key, "")
    if (
        event.error_code == audit.ErrorCode.INVALID_SCOPE
        or event.status == audit.Status.COMPLETED
    ):
        context["caller"] = body[fields.CLIENT_ID_FIELD]
    return event.model_copy(update={"context": context})


def completed_login(body: dict[str, str], scope: str) -> audit.AuditMessage:
    """Описывает запись в журнале после успешной выдачи токена.

    Если клиент оставил scope пустым, сервис выдаёт все доступные ему права.
    Поэтому в аудите отдельно проверяются запрошенный scope и выданный effective_scope.
    """
    event = audit.AuditMessage(
        service_name=audit.AUTH_SERVICE_NAME,
        operation=audit.Operation.AUTH_SERVICE_LOGIN,
        status=audit.Status.COMPLETED,
        kind=audit.Kind.DOMAIN,
        level=audit.Level.INFO,
        context={
            "stage": "write_response",
            "user_agent": audit.TEST_USER_AGENT,
            "effective_scope": scope,
        },
    )
    return login_parameters(event, body)


REGISTRY_FAILURE = login_failure(
    "SERVICE_UNAVAILABLE",
    "identify_client",
    "Service client registry unavailable",
    "Service client registry unavailable",
    (audit.Kind.INFRASTRUCTURE, audit.Level.ERROR),
)
UNKNOWN_CLIENT = login_failure(
    audit.ErrorCode.SERVICE_NOT_FOUND,
    "identify_client",
    audit.Message.UNKNOWN_SERVICE_CLIENT,
    "not found",
)
EMPTY_REQUEST = login_failure(
    audit.ErrorCode.EMPTY_LOGIN_REQUEST,
    "validate_request",
    audit.Message.EMPTY_LOGIN_REQUEST,
    "empty login request",
    (audit.Kind.VALIDATION, audit.Level.WARN),
)
INVALID_BODY = login_failure(
    "VALIDATION_FAILED",
    "decode_request",
    "Invalid login body",
    "cannot bind request",
    (audit.Kind.VALIDATION, audit.Level.DEBUG),
)


LOGIN_SUCCESS_CASES = (
    pytest.param(
        dict[str, str](
            grant_type=fields.GRANT_TYPE_CLIENT_CREDENTIALS,
            client_id=fields.CLIENT_ID_BOT,
            client_secret="",
            scope=fields.SCOPE_BOT,
        ),
        {
            fields.TOKEN_TYPE_FIELD: "Bearer",
            fields.EXPIRES_IN_FIELD: 3600,
            fields.SCOPE_FIELD: fields.SCOPE_BOT,
            fields.TOKEN_PAYLOAD_FIELD: {
                "iss": "zanuda-auth-service",
                "sub": fields.SUBJECT_BOT,
                "aud": ["zanuda-internal-api"],
                fields.EXPIRES_IN_FIELD: 3600,
            },
        },
        None,
        None,
        httpx.codes.OK,
        id="valid request",
    ),
    pytest.param(
        dict[str, str](
            grant_type=fields.GRANT_TYPE_CLIENT_CREDENTIALS,
            client_id=fields.CLIENT_ID_BOT,
            client_secret="",
            scope=fields.SCOPE_BOT,
        ),
        {
            fields.TOKEN_TYPE_FIELD: "Bearer",
            fields.EXPIRES_IN_FIELD: 3600,
            fields.SCOPE_FIELD: fields.SCOPE_BOT,
            fields.TOKEN_PAYLOAD_FIELD: {
                "iss": "zanuda-auth-service",
                "sub": fields.SUBJECT_BOT,
                "aud": ["zanuda-internal-api"],
                fields.EXPIRES_IN_FIELD: 3600,
            },
        },
        "UPDATE auth.service_clients SET scopes = ARRAY['bot', 'admin']::text[] WHERE client_id = 'bot'",
        "UPDATE auth.service_clients SET scopes = ARRAY['bot']::text[] WHERE client_id = 'bot'",
        httpx.codes.OK,
        id="valid with many scopes",
    ),
    pytest.param(
        dict[str, str](
            grant_type=fields.GRANT_TYPE_CLIENT_CREDENTIALS,
            client_id=fields.CLIENT_ID_BOT,
            client_secret="",
            scope="",
        ),
        {
            fields.TOKEN_TYPE_FIELD: "Bearer",
            fields.EXPIRES_IN_FIELD: 3600,
            fields.SCOPE_FIELD: "bot admin",
            fields.TOKEN_PAYLOAD_FIELD: {
                "iss": "zanuda-auth-service",
                "sub": fields.SUBJECT_BOT,
                "aud": ["zanuda-internal-api"],
                fields.EXPIRES_IN_FIELD: 3600,
            },
        },
        "UPDATE auth.service_clients SET scopes = ARRAY['bot', 'admin']::text[] WHERE client_id = 'bot'",
        "UPDATE auth.service_clients SET scopes = ARRAY['bot']::text[] WHERE client_id = 'bot'",
        httpx.codes.OK,
        id="valid with many scopes and empty scope",
    ),
)
"""Выдача токена сервисному клиенту по client_credentials.

- Клиенту выдан scope bot, и он запрашивает bot: 200 OK, Bearer-токен со scope bot.
- Клиенту выданы bot и admin, он запрашивает только bot: 200 OK, в ответе только bot.
- Клиенту выданы bot и admin, он оставляет scope пустым: 200 OK, в ответе оба scope.
"""


LOGIN_INVALID_REQUEST_CASES = (
    pytest.param(
        dict[str, str](
            grant_type=fields.GRANT_TYPE_CLIENT_CREDENTIALS,
            client_id=fields.CLIENT_ID_BOT,
            client_secret="",
            scope="bot bot admin",
        ),
        "invalid scope",
        fields.CLIENT_ID_BOT,
        None,
        None,
        fields.VAULT_SECRET_BUNDLE,
        httpx.codes.FORBIDDEN,
        login_failure(
            audit.ErrorCode.INVALID_SCOPE,
            "validate_scope",
            "Requested scope is not allowed",
            "invalid scope",
            (audit.Kind.VALIDATION, audit.Level.ERROR),
        ),
        id="invalid scope",
    ),
    pytest.param(
        dict[str, str](
            grant_type=fields.GRANT_TYPE_PASSWORD,
            client_id=fields.CLIENT_ID_BOT,
            client_secret="",
            scope=fields.SCOPE_BOT,
        ),
        "invalid grant type",
        fields.CLIENT_ID_BOT,
        None,
        None,
        fields.VAULT_SECRET_BUNDLE,
        httpx.codes.BAD_REQUEST,
        login_failure(
            audit.ErrorCode.INVALID_GRANT_TYPE,
            "validate_request",
            "Unsupported grant type",
            "invalid grant type",
            (audit.Kind.VALIDATION, audit.Level.WARN),
        ),
        id="invalid grant type",
    ),
    pytest.param(
        dict[str, str](
            grant_type=fields.GRANT_TYPE_CLIENT_CREDENTIALS,
            client_id="invalid",
            client_secret="",
            scope="",
        ),
        common_errors.INVALID_CLIENT_ERROR,
        fields.CLIENT_ID_BOT,
        None,
        None,
        fields.VAULT_SECRET_BUNDLE,
        httpx.codes.UNAUTHORIZED,
        UNKNOWN_CLIENT,
        id=common_errors.INVALID_CLIENT_ERROR,
    ),
    pytest.param(
        dict[str, str](
            grant_type=fields.GRANT_TYPE_CLIENT_CREDENTIALS,
            client_id=fields.CLIENT_ID_BOT,
            client_secret="",
            scope=fields.SCOPE_BOT,
        ),
        "client is inactive",
        fields.CLIENT_ID_BOT,
        "update auth.service_clients SET is_active = false WHERE client_id = 'bot'",
        "update auth.service_clients SET is_active = true WHERE client_id = 'bot'",
        fields.VAULT_SECRET_BUNDLE,
        httpx.codes.UNAUTHORIZED,
        login_failure(
            audit.ErrorCode.CLIENT_INACTIVE,
            "identify_client",
            audit.Message.INACTIVE_CLIENT,
            "client is inactive",
        ),
        id=common_errors.INACTIVE_CLIENT_ERROR,
    ),
    pytest.param(
        dict[str, str](
            grant_type=fields.GRANT_TYPE_CLIENT_CREDENTIALS,
            client_id=fields.CLIENT_ID_BOT,
            client_secret="",
            scope=fields.SCOPE_BOT,
        ),
        common_errors.INVALID_CLIENT_SECRET_ERROR,
        fields.CLIENT_ID_BOT,
        None,
        None,
        fields.WRONG_SECRET_BUNDLE,
        httpx.codes.UNAUTHORIZED,
        login_failure(
            audit.ErrorCode.INVALID_SECRET,
            "verify_secret",
            audit.Message.INVALID_CLIENT_SECRET,
            "invalid client secret",
            (audit.Kind.DOMAIN, audit.Level.WARN),
        ),
        id=common_errors.INVALID_CLIENT_SECRET_ERROR,
    ),
    pytest.param(
        dict[str, str](
            grant_type=fields.GRANT_TYPE_CLIENT_CREDENTIALS,
            client_id=fields.CLIENT_ID_BOT,
            client_secret="",
            scope=fields.SCOPE_BOT,
        ),
        "invalid client secret",
        fields.CLIENT_ID_BOT,
        None,
        None,
        fields.NO_VAULT_SECRET_BUNDLE,
        httpx.codes.UNAUTHORIZED,
        login_failure(
            audit.ErrorCode.VAULT_SECRET_NOT_FOUND,
            "verify_secret",
            audit.Message.NOT_FOUND_VAULT_SECRET,
            "client secret not found in vault",
            (audit.Kind.INFRASTRUCTURE, audit.Level.ERROR),
        ),
        id="no vault client secret",
    ),
)
"""Отказы при выдаче токена сервисному клиенту.

- Клиент запрашивает «bot bot admin», хотя ему выдан только bot: 403 Forbidden.
- Передан grant_type=password: 400 Bad Request.
- Передан неизвестный client_id: 401 Unauthorized.
- Клиент выключен в PostgreSQL: 401 Unauthorized.
- Секрет из запроса не совпадает с секретом клиента: 401 Unauthorized.
- В Vault отсутствует секрет этого клиента: 401 Unauthorized.
"""


LOGIN_INVALID_BODY_CASES = (
    pytest.param(
        dict[str, str](),
        common_errors.EMPTY_LOGIN_REQUEST_ERROR,
        httpx.codes.BAD_REQUEST,
        EMPTY_REQUEST,
        id="empty body",
    ),
    pytest.param(
        {"invalid-json": "invalid-json"},
        common_errors.EMPTY_LOGIN_REQUEST_ERROR,
        httpx.codes.BAD_REQUEST,
        EMPTY_REQUEST,
        id="invalid json",
    ),
    pytest.param(
        {"grant_type": "client_credentials", "client_secret": "x"},
        common_errors.INVALID_CLIENT_ERROR,
        httpx.codes.UNAUTHORIZED,
        UNKNOWN_CLIENT,
        id="invalid client",
    ),
)
"""Ошибки тела запроса на выдачу токена.

- Передан пустой JSON-объект: 400 Bad Request.
- Передан JSON-объект только с неизвестным полем invalid-json: 400 Bad Request.
- Указаны grant_type и client_secret, пропущен client_id: 401 Unauthorized.
"""
