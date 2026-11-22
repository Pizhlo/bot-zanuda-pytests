"""Проверки сообщений аудита auth-service."""

import httpx

import pytest

from src.common import audit, fields
from src.models.resource import ResourceChangeMessage


CALLER = "caller"


def assert_audit_payload(
    message: bytes | None,
    expected: audit.AuditMessage | None,
    missing_message: str = "Нет сообщений в очереди",
) -> None:
    """Сверяет событие отказа. Успешный запрос оставляет очередь ошибок пустой."""
    if expected is None:
        assert message is None, "Успешный запрос опубликовал событие в очереди ошибок"
        return
    if not message:
        pytest.fail(missing_message)
    actual = audit.AuditMessage.model_validate_json(message)
    assert actual.context is not None and actual.current_time
    if fields.USER_ID_FIELD not in (expected.context or {}):
        assert fields.USER_ID_FIELD not in actual.context
    if CALLER not in (expected.context or {}):
        assert CALLER not in actual.context
    audit.assert_audit_message(expected, actual)
    audit.assert_audit_message_context(expected, actual)


def assert_request_audit(
    message: bytes | None,
    expected: audit.AuditMessage | None,
    response: httpx.Response,
    token: str | None,
    request: ResourceChangeMessage | None = None,
) -> None:
    """Проверяет, что сообщение об отказе относится к запросу фильтрации или синхронизации.

    Для фильтрации заметок ожидается X-Request-ID из заголовка. При синхронизации ресурса
    приоритет имеет request_id из тела, даже если сервис отклонил JWT. После успешной
    операции очередь ошибок должна остаться пустой.
    """
    if expected is None:
        assert_audit_payload(message, None)
        return
    if token and message and token.encode() in message:
        pytest.fail("JWT попал в сообщение аудита")
    request_id = response.request.headers["X-Request-ID"]
    context = dict(expected.context or {})
    if request is not None:
        request_id = request.request_id
        if context.get("stage") != audit.AUTHENTICATE:
            context.update(resource_context(request))
    if (
        context.get("stage") != audit.AUTHENTICATE
        or expected.error_code == "VALIDATION_FAILED"
    ):
        context[CALLER] = fields.CLIENT_ID_BOT
    assert_audit_payload(
        message,
        expected.model_copy(update={"request_id": request_id, "context": context}),
    )


def resource_context(request: ResourceChangeMessage) -> dict[str, str]:
    """Собирает сведения о ресурсе, которые должны попасть в аудит синхронизации.

    Владелец ресурса может отличаться от пользователя, который запросил изменение.
    Поэтому owner_id сверяется по данным ресурса, а личность пользователя проверяется отдельно.
    """
    context = {
        "resource_type": request.resource.type,
        "resource_id": request.resource.id,
        "resource_operation": request.operation,
        "change_type": request.change_type,
    }
    relations = request.relations
    if (
        relations
        and relations.owner
        and relations.owner.type == fields.ResourceType.USER
    ):
        context["owner_id"] = relations.owner.id
    if (
        relations
        and relations.parent
        and relations.parent.type == fields.ResourceType.SPACE
    ):
        context["parent_space_id"] = relations.parent.id
    return context


def assert_login_audit(
    raw: bytes | None,
    expected: audit.AuditMessage,
    response: httpx.Response,
    secret: str = "",
) -> None:
    """Проверяет, как сервис зафиксировал результат конкретной попытки входа.

    При отказе в RabbitMQ ожидается событие с тем же request_id и причиной отказа.
    При успешном входе очередь ошибок должна остаться пустой.
    """
    request_id = response.request.headers["X-Request-ID"]
    event = expected.model_copy(update={"request_id": request_id})
    completed = event.status == audit.Status.COMPLETED
    access = response.json()["access_token"] if completed else ""
    if raw is not None:
        assert_no_credentials(raw.decode(), secret, access)
    assert_audit_payload(raw, None if completed else event)


def assert_no_credentials(output: str, secret: str, access: str) -> None:
    """Проверяет, что в аудит не попали секрет клиента и токен.

    При утечке тест завершается с общим сообщением, чтобы не повторить секрет в отчёте pytest.
    """
    forbidden = ("client_secret", "access_token", "Bearer ", secret, access)
    if any(credential and credential in output for credential in forbidden):
        pytest.fail("В аудит попали данные авторизации")
