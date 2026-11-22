"""Проверки сопоставления событий аудита с запросами по request_id."""

import unittest
from uuid import uuid4

from assertions.auth_service import assert_audit_payload
from src.common import audit


class TestAuditCorrelation(unittest.TestCase):
    """Проверяет, что при известном request_id учитывается только событие нужного запроса."""

    def test_foreign_request_id(self) -> None:
        """Тест проверяет, что сообщение о предыдущей попытке входа не скроет потерю текущего события.

        Две попытки входа могут завершиться одинаковой ошибкой. Поэтому сообщения в тесте
        различаются только значением request_id. Оба UUID корректны, чтобы исключить отказ
        из-за неверного формата. Проверка должна отклонить сообщение с чужим request_id
        и принять сообщение с идентификатором ожидаемого запроса.
        """
        expected = audit.AuditMessage(
            service_name=audit.AUTH_SERVICE_NAME,
            operation=audit.Operation.AUTH_SERVICE_LOGIN,
            request_id=str(uuid4()),
            level=audit.Level.WARN,
            context={"stage": "authenticate"},
            current_time="2026-01-01T00:00:00Z",
        )
        other = expected.model_copy(update={"request_id": str(uuid4())})

        with self.assertRaisesRegex(AssertionError, "request_id"):
            assert_audit_payload(other.model_dump_json().encode(), expected)
        assert_audit_payload(expected.model_dump_json().encode(), expected)
