"""Проверки аудита входа при сбое PostgreSQL и при отсутствии заголовка X-Request-ID."""

from collections.abc import Callable

from uuid import UUID

import httpx

from assertions.auth_service import (
    assert_audit_payload,
    assert_local_audit,
    assert_login_audit,
)
from parameters.auth_service.auth import (
    EMPTY_REQUEST,
    REGISTRY_FAILURE,
    login_parameters,
)
from src.api_clients.auth_service import AuthServiceV0APIClient
from src.common import audit, fields
from src.storages.postgres_client import PostgresClient
from tests.fixtures.rabbitmq import AuditStream
from tests.fixtures.service_log import ServiceLog


def test_login_registry_timeout(
    auth_service_v0_api_client: AuthServiceV0APIClient,
    postgres_client: PostgresClient,
    get_client_secret: Callable[[str], str],
    audit_stream: AuditStream,
    main_log: ServiceLog,
) -> None:
    """Тест проверяет, как сервис фиксирует отказ во входе при таймауте чтения из PostgreSQL.

    Клиент отправляет верный секрет. Тест блокирует таблицу auth.service_clients, чтобы сервис
    не успел получить данные клиента. Когда время ожидания истечёт, клиент должен получить
    500 Internal Server Error. В журнале и в RabbitMQ ожидается по одному итоговому событию
    с кодом SERVICE_UNAVAILABLE на этапе identify_client. По этому коду можно отличить
    сбой базы данных от ошибки в реквизитах клиента.
    """
    secret = get_client_secret(fields.CLIENT_ID_BOT)
    body = {
        "grant_type": fields.GRANT_TYPE_CLIENT_CREDENTIALS,
        "client_id": fields.CLIENT_ID_BOT,
        "client_secret": secret,
        "scope": fields.SCOPE_BOT,
    }
    with postgres_client.raw_connection.transaction():
        postgres_client.execute(
            "LOCK TABLE auth.service_clients IN ACCESS EXCLUSIVE MODE"
        )
        response = auth_service_v0_api_client.login(body)

    assert response.status_code == httpx.codes.INTERNAL_SERVER_ERROR
    assert response.json() == {"error": "internal server error"}
    with audit_stream() as raw:
        assert_login_audit(
            raw, login_parameters(REGISTRY_FAILURE, body), response, main_log, secret
        )


def test_generated_login_correlation(
    auth_service_v0_api_client: AuthServiceV0APIClient,
    audit_stream: AuditStream,
    main_log: ServiceLog,
) -> None:
    """Тест проверяет, что сервис назначает единый request_id для попытки входа без X-Request-ID.

    Клиент отправляет пустой JSON-объект. Сервис должен ответить 400 Bad Request и записать
    ошибку EMPTY_LOGIN_REQUEST на этапе validate_request. Сгенерированный сервисом ненулевой
    UUID должен совпадать в записях о начале и завершении запроса и в сообщении RabbitMQ.
    """
    response = auth_service_v0_api_client.client.post("/api/v0/auth/login", json={})

    assert response.status_code == httpx.codes.BAD_REQUEST
    assert response.json() == {"error": "empty login request"}
    with audit_stream() as raw:
        assert raw
        request_id = audit.AuditMessage.model_validate_json(raw).request_id
        assert request_id and UUID(request_id).int
        event = login_parameters(EMPTY_REQUEST, {}).model_copy(
            update={"request_id": request_id}
        )
        assert_audit_payload(raw, event)
        assert_local_audit(
            main_log.wait(request_id, 'msg="audit event"', count=2), event
        )
