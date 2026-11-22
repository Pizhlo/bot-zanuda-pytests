"""Выдача настоящего JWT временному клиенту и изменение его прав между запросами."""

from collections.abc import Callable
from functools import partial

import httpx
import pytest

from assertions.auth_service import assert_login_audit
from parameters.auth_service import auth, service_scope as cases
from src.api_clients.auth_service import AuthServiceV0APIClient
from src.common import fields
from src.storages.postgres_client import PostgresClient
from tests.fixtures import auth_jwt, rabbitmq, service_log as logs

type SetScopes = Callable[[list[str]], dict[str, str]]


def update_scopes(
    postgres: PostgresClient, credentials: dict[str, str], scopes: list[str]
) -> dict[str, str]:
    """Меняет только права временного клиента, чтобы перепроверить уже выданный JWT."""
    postgres.execute(
        "UPDATE auth.service_clients SET scopes = %s WHERE client_id = %s",
        (scopes, credentials[fields.CLIENT_ID_FIELD]),
    )
    return credentials


@pytest.fixture()
def set_scopes(
    postgres_client: PostgresClient, empty_scope_credentials: dict[str, str]
) -> SetScopes:
    """Изолирует смену прав от общего бота и других тестов.

    Фикстура empty_scope_credentials удаляет клиента и секрет даже после сбоя проверки.
    """
    return partial(update_scopes, postgres_client, empty_scope_credentials)


@pytest.fixture()
def scope_token(
    scope_case: cases.ScopeCase,
    set_scopes: SetScopes,
    auth_service_v0_api_client: AuthServiceV0APIClient,
    audit_stream: rabbitmq.AuditStream,
    service_log: logs.ServiceLog | None,
) -> str:
    """Проверяет выдачу токена до использования на защищённом маршруте.

    Если клиент указал список прав, ответ и JWT должны сохранить его написание и порядок.
    Аудит различает запрошенные и выданные права даже при отсутствии поля в запросе.
    """
    body = dict(set_scopes(scope_case.registered))
    if scope_case.requested is not None:
        body[fields.SCOPE_FIELD] = scope_case.requested
    response = auth_service_v0_api_client.login(body)
    assert response.status_code == httpx.codes.OK
    assert response.json()[fields.SCOPE_FIELD] == scope_case.issued
    token: str = response.json()["access_token"]
    auth_jwt.check_token_fields(token, {fields.SCOPE_FIELD: scope_case.issued})
    with audit_stream() as raw:
        assert_login_audit(
            raw,
            auth.completed_login(body, scope_case.issued),
            response,
            service_log,
            body["client_secret"],
        )
    return token
