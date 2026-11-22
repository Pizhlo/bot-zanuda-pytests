import logging
from typing import Callable

import httpx
import pytest

from assertions.auth_service import assert_login_audit
from tests.fixtures import auth_jwt, rabbitmq, service_log as logs, vault
from parameters.auth_service.auth import (
    INVALID_BODY,
    completed_login,
    login_parameters,
    LOGIN_INVALID_BODY_CASES,
    LOGIN_INVALID_REQUEST_CASES,
    LOGIN_SUCCESS_CASES,
)
from src.api_clients.auth_service import AuthServiceV0APIClient
from src.common import audit, fields
from src.common.server_error_logging import log_internal_server_error
from src.storages.postgres_client import PostgresClient
from tests.auth_service.api.v0.auth_login_support import postgres_sql_migration

logger = logging.getLogger(__name__)


class TestAuthServiceV0Login:
    """Тесты для проверки авторизации"""

    @pytest.mark.parametrize(
        ("req", "expected_fields", "up_sql", "down_sql", "expected_status_code"),
        LOGIN_SUCCESS_CASES,
    )
    def test_success_basic(  # noqa: WPS211, WPS231
        self,
        auth_service_v0_api_client: AuthServiceV0APIClient,
        audit_stream: rabbitmq.AuditStream,
        service_log: logs.ServiceLog | None,
        postgres_client: PostgresClient,
        req: dict[str, str],
        up_sql: str | None,
        down_sql: str | None,
        expected_fields: dict,
        expected_status_code: int,
        get_client_secret: Callable[[str], str],
    ) -> None:
        """Получает JWT для сервисного клиента по секрету из Vault.
        Проверяет тип, срок действия, выданный scope и подписанные поля токена.
        """
        with postgres_sql_migration(postgres_client, up_sql, down_sql):
            assert postgres_client.raw_connection.info is not None
            client_secret = get_client_secret(req["client_id"])
            req = {**req, "client_secret": client_secret}

            response = auth_service_v0_api_client.login(req)

            log_internal_server_error(response, logger, fields.ERROR_FIELD)

            assert expected_status_code == response.status_code
            response_data = response.json()

            assert (
                expected_fields[fields.TOKEN_TYPE_FIELD]
                == response_data[fields.TOKEN_TYPE_FIELD]
            )
            assert (
                expected_fields[fields.EXPIRES_IN_FIELD]
                == response_data[fields.EXPIRES_IN_FIELD]
            )
            assert (
                expected_fields[fields.SCOPE_FIELD] == response_data[fields.SCOPE_FIELD]
            )

            with audit_stream() as raw:
                assert_login_audit(
                    raw,
                    completed_login(req, expected_fields[fields.SCOPE_FIELD]),
                    response,
                    service_log,
                    client_secret,
                )

            auth_jwt.check_token_fields(
                token=response_data["access_token"],
                expected_fields=expected_fields["token_payload"],
            )

    @pytest.mark.parametrize(
        (
            "req",
            "expected_message",
            "client_id",
            "up_sql",
            "down_sql",
            "login_secret_bundle",
            "expected_status_code",
            "expected_event",
        ),
        LOGIN_INVALID_REQUEST_CASES,
        indirect=["login_secret_bundle"],
    )
    def test_invalid_requests(  # noqa: WPS211, WPS231
        self,
        auth_service_v0_api_client: AuthServiceV0APIClient,
        audit_stream: rabbitmq.AuditStream,
        service_log: logs.ServiceLog | None,
        postgres_client: PostgresClient,
        req: dict[str, str],
        up_sql: str | None,
        down_sql: str | None,
        expected_message: str,
        expected_event: audit.AuditMessage,
        client_id: str,
        expected_status_code: int,
        login_secret_bundle: vault.LoginSecretBundle,
    ) -> None:
        """Проверяет отказ в выдаче токена при неверных реквизитах, состоянии клиента или параметрах доступа.

        Неизвестный или отключённый клиент, неверный секрет и отсутствие секрета в Vault приводят к 401 Unauthorized.
        Неподдерживаемый grant_type даёт 400 Bad Request, а попытка получить невыданные права — 403 Forbidden.
        """
        with postgres_sql_migration(postgres_client, up_sql, down_sql):
            assert postgres_client.raw_connection.info is not None

            client_secret = login_secret_bundle.get_secret(client_id)
            req = {**req, "client_secret": client_secret}

            with login_secret_bundle.around_login(client_id):
                response = auth_service_v0_api_client.login(req)

            log_internal_server_error(response, logger, fields.ERROR_FIELD)

            assert expected_status_code == response.status_code
            assert expected_message == response.json()[fields.ERROR_FIELD]
            with audit_stream() as raw:
                assert_login_audit(
                    raw,
                    login_parameters(expected_event, req),
                    response,
                    service_log,
                    client_secret,
                )

    @pytest.mark.parametrize(  # noqa: WPS211
        (
            "body",
            "expected_message",
            "expected_status_code",
            "expected_event",
        ),
        LOGIN_INVALID_BODY_CASES,
    )
    def test_invalid_body(  # noqa: WPS211
        self,
        auth_service_v0_api_client: AuthServiceV0APIClient,
        audit_stream: rabbitmq.AuditStream,
        service_log: logs.ServiceLog | None,
        body: dict[str, str],
        expected_message: str,
        expected_event: audit.AuditMessage,
        expected_status_code: int,
    ) -> None:
        """Проверяет, как сервис отвечает на неполный запрос о выдаче токена.

        Пустой объект и объект с одним неизвестным полем дают 400 Bad Request. Если переданы секрет и grant_type,
        но отсутствует идентификатор клиента, сервис отвечает 401 Unauthorized.
        """
        response = auth_service_v0_api_client.login(body)

        log_internal_server_error(response, logger, fields.ERROR_FIELD)

        assert expected_status_code == response.status_code
        assert expected_message == response.json()[fields.ERROR_FIELD]
        with audit_stream() as raw:
            assert_login_audit(
                raw, login_parameters(expected_event, body), response, service_log
            )

    def test_malformed_login(
        self,
        auth_service_v0_api_client: AuthServiceV0APIClient,
        audit_stream: rabbitmq.AuditStream,
        service_log: logs.ServiceLog | None,
    ) -> None:
        """Тест проверяет аудит входа, когда клиент отправил незаконченный JSON с секретом.

        Если сервис не смог разобрать тело, клиент должен получить 400 Bad Request с сообщением
        «cannot bind request». В очереди RabbitMQ ожидается одно событие с кодом VALIDATION_FAILED
        на этапе decode_request и с идентификатором исходного запроса. Секрет из запроса не должен попасть в аудит.
        """
        marker = "unparsed-secret-4791"
        response = auth_service_v0_api_client.login(
            f'{{"client_secret":"{marker}",'.encode()
        )

        assert response.status_code == httpx.codes.BAD_REQUEST
        assert response.json() == {"error": "cannot bind request"}
        with audit_stream() as raw:
            assert_login_audit(raw, INVALID_BODY, response, service_log, marker)
