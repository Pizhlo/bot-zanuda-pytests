"""Проверки локального журнала аудита auth-service по запросам и ответам сервиса."""

import re
import shlex
import socket
from collections.abc import Iterable
from datetime import datetime

import pytest

from parameters.auth_service.decision_history import Operation
from parameters.auth_service.wire_decisions import PRIVATE_VALUE
from src.common import fields
from src.models.decision import DecisionPayload as Payload
from tests.fixtures.service_log import ServiceLog

OUTCOME = "decision"


def log_fields(tokens: Iterable[str], separator: str) -> dict[str, str]:
    """Разделяет имя и значение по первому разделителю, сохраняя двоеточия в именах объектов OpenFGA и серверном времени."""
    attributes = {}
    for token in tokens:
        key, found, field_text = token.partition(separator)
        if found:
            attributes[key] = field_text
    return attributes


def completed_contexts(
    log: ServiceLog, request_id: str, token: str, count: int = 1
) -> list[dict[str, str]]:
    """Читает все события запроса в порядке записи. Проверяет отсутствие секретов и в остальных строках процесса."""
    output = log.wait(request_id, 'msg="audit event"', count)
    if (
        (token and token in output)
        or PRIVATE_VALUE in output
        or re.search(r"\bauthorization\s*[:=]", output, re.IGNORECASE)
    ):
        pytest.fail(
            "В логе тестового процесса обнаружены данные авторизации или недоверенного контекста"
        )

    contexts = []
    for line in output.splitlines():
        if 'msg="audit event"' in line and request_id in line:
            event = log_fields(shlex.split(line), "=")
            if event.get(fields.REQUEST_ID_FIELD) == request_id:
                contexts.append(completed_context(event))
    return contexts


def completed_context(event: dict[str, str]) -> dict[str, str]:
    """Проверяет событие о завершении одиночной проверки и возвращает его контекст.

    Из текстовой записи Go slog извлекает поля запроса и единственного действия
    в общий словарь. Проверяет этап завершения и счётчики решений.
    """
    assert (event["service_name"], event["operation"], event["status"]) == (
        "auth-service",
        "check_decision",
        "completed",
    )
    assert (event["kind"], event["level"]) == ("domain", "info")
    raw = event["context"]
    assert raw.startswith("map[") and raw.endswith("]")
    # Go slog разделяет поля пробелами без кавычек. Такой разбор подходит
    # только для значений без пробелов, например UUID и имён отношений.
    # В checks одно действие, поэтому его поля можно разобрать вместе с полями запроса.
    flattened = re.sub(r"checks:\[map\[([^\[\]]+)\]\]", r"\1", raw[4:-1])
    tokens = flattened.split()
    if any(":" not in token for token in tokens):
        pytest.fail("Неоднозначное значение с пробелом в текстовом контексте аудита")
    context = log_fields(tokens, ":")
    assert context["stage"] == "completed"
    assert_single_counts(context)
    return context


def assert_single_counts(context: dict[str, str]) -> None:
    """Проверяет счётчики аудита для единственной проверки с check_id one.

    При allow ожидает одно разрешение и ноль отказов, при deny — ноль разрешений
    и один отказ.
    """
    assert context["checks_count"] == "1" and context[fields.CHECK_ID_FIELD] == "one"
    assert context["allowed_count"] == str(int(context[OUTCOME] == "allow"))
    assert context["denied_count"] == str(int(context[OUTCOME] == "deny"))


def assert_operation_context(
    ctx: dict[str, str], decision: Payload, body: Payload, case: Operation
) -> None:
    """Сверяет действие и ресурс в журнале с запросом, а решение и версии политик — с ответом.

    Для создания заметки и смены роли проверяет отношение на родительском пространстве.
    При создании общего пространства ожидает <nil> в полях объекта и отношения OpenFGA.
    Для смены роли также сверяет участника, назначаемую роль и признак владения.
    """
    meta = decision[fields.META_FIELD]
    resource = body[fields.CHECKS_FIELD][0][fields.RESOURCE_FIELD]
    target = resource["attributes"].get("space_id") or resource["id"]
    expected = {
        "caller": "bot",
        "subject": meta["subject"],
        "action": case.action,
        "resource": "{type}:{id}".format_map(resource),
        "checked_object": f"space:{target}" if case.relation else "<nil>",
        "checked_relation": case.relation or "<nil>",
        "decision": decision[fields.RESULTS_FIELD][0][fields.RESULT_FIELD],
        fields.DECISION_ID_FIELD: decision[fields.DECISION_ID_FIELD],
        "policy_version": meta[fields.POLICY_VERSION_FIELD],
        "authorization_model_id": meta[fields.AUTHORIZATION_MODEL_ID_FIELD],
    }
    if case.action == "create" and case.kind == "space":
        expected["space_type"] = resource["attributes"]["space_type"]
    if case.kind == "member":
        action = body[fields.CHECKS_FIELD][0][fields.ACTION_FIELD]
        expected.update(
            target_user_id=resource["id"],
            role=action["attributes"]["role"],
            target_is_owner="false",
        )
    assert {key: ctx[key] for key in expected} == expected


def assert_server_origin(ctx: dict[str, str], begin: datetime, end: datetime) -> None:
    """Проверяет время обработки и адрес реального клиента, отправившего запрос по сети стенда."""
    assert begin <= datetime.fromisoformat(ctx["timestamp"]) <= end
    client_addresses = socket.gethostbyname_ex(socket.gethostname())[2]
    assert ctx["ip_address"].rsplit(":", 1)[0] in client_addresses


def completed_for_decision(
    log: ServiceLog, decision: Payload, token: str
) -> dict[str, str]:
    """Читает единственное событие конкретного HTTP-запроса и сверяет UUID принятого решения."""
    contexts = completed_contexts(log, decision[fields.REQUEST_ID_FIELD], token)
    assert len(contexts) == 1
    assert contexts[0][fields.DECISION_ID_FIELD] == decision[fields.DECISION_ID_FIELD]
    return contexts[0]


def assert_logged_replay(
    log: ServiceLog, responses: tuple[Payload, Payload], token: str
) -> None:
    """Проверяет два события аудита для повторных запросов с одним request_id.

    Сверяет решения и их decision_id с HTTP-ответами в порядке отправки запросов.
    У двух попыток должны быть разные decision_id.
    """
    first, second = responses
    assert first[fields.DECISION_ID_FIELD] != second[fields.DECISION_ID_FIELD]
    contexts = completed_contexts(log, first[fields.REQUEST_ID_FIELD], token, count=2)
    actual = [(ctx[fields.DECISION_ID_FIELD], ctx["decision"]) for ctx in contexts]
    assert actual == [
        (
            resp[fields.DECISION_ID_FIELD],
            resp[fields.RESULTS_FIELD][0][fields.RESULT_FIELD],
        )
        for resp in responses
    ]
