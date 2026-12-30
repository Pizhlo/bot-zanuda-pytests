"""Проверки доставки аудита в RabbitMQ и сохранения решения при обрыве связи."""

from typing import Any

from src.common import fields
from src.models.decision import DecisionPayload
from src.storages.postgres_client import PostgresClient


def assert_completed(event: dict[str, Any], decision: DecisionPayload) -> None:
    """Проверяет, что событие RabbitMQ сообщает о завершении проверки прав.

    Сверяет request_id, decision_id и решение по первому действию с HTTP-ответом.
    """
    expected = {
        "status": "completed",
        "level": "info",
        "kind": "domain",
        "operation": "check_decision",
        fields.REQUEST_ID_FIELD: decision[fields.REQUEST_ID_FIELD],
    }
    assert {key: event[key] for key in expected} == expected
    assert (
        event["context"][fields.DECISION_ID_FIELD] == decision[fields.DECISION_ID_FIELD]
    )
    assert (
        event["context"][fields.CHECKS_FIELD][0]["decision"]
        == decision[fields.RESULTS_FIELD][0][fields.RESULT_FIELD]
    )


def assert_saved_delivery(
    postgres_client: PostgresClient, decision: DecisionPayload
) -> None:
    """Проверяет, что решение по первому действию сохранено в PostgreSQL даже при сбое доставки аудита.

    Находит запись по request_id и decision_id и сверяет результат с HTTP-ответом.
    """
    saved = postgres_client.fetch_one(
        "SELECT checks->0->>'result' AS result FROM auth.decisions WHERE decision_id = %s AND request_id = %s",
        (decision[fields.DECISION_ID_FIELD], decision[fields.REQUEST_ID_FIELD]),
    )
    assert saved == {"result": decision[fields.RESULTS_FIELD][0][fields.RESULT_FIELD]}


def assert_delivery_log(logs: str, decision: DecisionPayload) -> None:
    """Проверяет, что в журнале одного запроса есть и решение, и ошибка доставки аудита.

    Запись о завершении проверки должна содержать decision_id и результат первого действия
    из HTTP-ответа. Обе записи должны относиться к одному request_id.
    """
    lines = [
        line for line in logs.splitlines() if decision[fields.REQUEST_ID_FIELD] in line
    ]
    assert any(
        "audit event" in line
        and decision[fields.DECISION_ID_FIELD] in line
        and f"decision:{decision[fields.RESULTS_FIELD][0][fields.RESULT_FIELD]}" in line
        and "completed" in line
        for line in lines
    )
    assert any("decision audit delivery failed" in line for line in lines)
