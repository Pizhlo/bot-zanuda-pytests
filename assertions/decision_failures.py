"""Содержимое обязательного аудита при отказах зависимостей decisions/check."""

from typing import Any
from uuid import UUID

from parameters.auth_service.decision_faults import Fault
from src.common import audit, fields
from tests.fixtures.rabbitmq import QueueMessage


def assert_failure_audit(
    delivery: QueueMessage, fault: Fault, request_id: str, model_id: str
) -> None:
    """Сверяет отказ с конкретным запросом и проверяет границу, на которой уже вычислено решение."""
    with delivery as raw:
        assert raw is not None
        event = audit.AuditMessage.model_validate_json(raw)
        assert (
            event.request_id,
            event.operation,
            event.status,
            event.error_code,
            event.message,
        ) == (
            request_id,
            "check_decision",
            audit.Status.FAILED,
            fault.code,
            fault.message,
        )
        context = event.context or {}
        assert context["stage"] == fault.stage
        check_failure_stage(context, fault, model_id)


def check_failure_stage(context: dict[str, Any], fault: Fault, model_id: str) -> None:
    """Проверяет, какие сведения о решении попали в аудит при сбое зависимости.

    При ошибке записи в PostgreSQL ожидает decision_id, результат проверки с check_id one,
    идентификатор модели OpenFGA и префикс версии политики Casbin. При сбое идентификации
    или проверки отношений в аудите не должно быть ни decision_id, ни решения.
    """
    if fault.dependency == "storage":
        expected = "deny" if fault.scenario == "deny" else "allow"
        assert (
            UUID(context["decision_id"]).int
            and context[fields.CHECKS_FIELD][0]["decision"] == expected
        )
        assert context[fields.CHECKS_FIELD][0][fields.CHECK_ID_FIELD] == "one"
        assert context[fields.AUTHORIZATION_MODEL_ID_FIELD] == model_id and context[
            fields.POLICY_VERSION_FIELD
        ].startswith("casbin:sha256:")
    else:
        assert "decision_id" not in context and "decision" not in context
        assert all(
            "decision" not in check for check in context.get(fields.CHECKS_FIELD, [])
        )
