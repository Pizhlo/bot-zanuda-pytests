"""Проверки права чтения на штатном экземпляре с прерываемым AMQP-каналом."""

import time
from typing import Any

import pytest

from assertions.decisions import assert_decision
from parameters.auth_service import decisions as actions
from parameters.auth_service.decision_history import CompletedRead
from src.common import fields
from src.models.decision import Actor, decision_request
from tests.fixtures.decisions import DecisionClient
from tests.fixtures.service_log import POLL_SECONDS, ServiceLog


def check_read(
    client: DecisionClient, actor: Actor, shared: str, case: CompletedRead
) -> dict[str, Any]:
    """Отправляет запрос с новым request_id на проверку права чтения общего пространства.

    Ожидает HTTP 200 OK, сверяет решение и причину со сценарием и возвращает тело ответа.
    """
    body = decision_request(actor, actions.READ, fields.ResourceType.SPACE, shared)
    return assert_decision(
        client.check(actor, body), body, case.allowed, case.reason
    )


def wait_for_disconnect(
    client: DecisionClient, actor: Actor, shared: str, log: ServiceLog
) -> None:
    """Дожидается записи об ошибке доставки аудита после разрыва связи с RabbitMQ.

    До десяти секунд отправляет пробные запросы о праве чтения пространства
    и ищет в журнале ошибку с request_id одной из этих попыток.
    """
    deadline = time.monotonic() + 10
    attempts: set[str] = set()
    while time.monotonic() < deadline:
        body = decision_request(actor, actions.READ, fields.ResourceType.SPACE, shared)
        client.check(actor, body).raise_for_status()
        attempts.add(body[fields.REQUEST_ID_FIELD])
        if any(
            "decision audit delivery failed" in line
            and any(key in line for key in attempts)
            for line in log.read().splitlines()
        ):
            return
        time.sleep(POLL_SECONDS)
    pytest.fail("Нет подтверждения разрыва AMQP в изолированном экземпляре")
