"""Несколько независимых проверок прав одного пользователя."""

from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from assertions import decisions as verify
from parameters.auth_service import decisions as cases
from src.common import fields
from src.models import decision as model
from src.storages.postgres_client import PostgresClient
from tests.fixtures.decisions import DecisionClient
from tests.fixtures.owner_request import OwnerRequest
from tests.fixtures.rabbitmq import QueueMessage

CHECKS = "checks"
OUTCOMES = "results"
CHECK_ID = "check_id"
type Payload = dict[str, Any]


def repeated_reads(check: Payload, count: int) -> list[Payload]:
    """Одинаковые действия различаются только идентификаторами клиента."""
    return [{**check, CHECK_ID: f"owner-{index}"} for index in range(count)]


@pytest.mark.parametrize("role", (model.Role.OWNER, model.Role.OUTSIDER))
def test_hundred_checks(
    actors: dict[model.Role, model.Actor],
    spaces: dict[str, str],
    decisions: DecisionClient,
    postgres_client: PostgresClient,
    role: model.Role,
) -> None:
    """Для ста чтений владелец получает сто разрешений, посторонний — сто отказов.

    Без options причины скрыты в ответе и полностью доступны в единственной строке истории.
    """
    actor = actors[role]
    body = model.decision_request(
        actor, cases.READ, fields.ResourceType.SPACE, spaces["shared"]
    )
    body.pop("options")
    body[CHECKS] = repeated_reads(body[CHECKS][0], 100)
    response = decisions.check(actor, body)
    assert response.status_code == httpx.codes.OK
    verify.assert_batch_reads(
        response.json(), body, role == model.Role.OWNER, postgres_client
    )


def mixed_checks(actor: model.Actor, space: str) -> list[Payload]:
    """Маска запрещает только одно изменение, неизвестная заметка недоступна."""
    rename = model.decision_request(
        actor, "update", "space", space, action_attributes={"field_mask": ["timestamp"]}
    )
    missing = model.decision_request(actor, cases.READ, "note", str(uuid4()))
    read = model.decision_request(actor, cases.READ, "space", space)
    return [
        {**rename[CHECKS][0], CHECK_ID: "rename"},
        {**read[CHECKS][0], CHECK_ID: "A"},
        {**missing[CHECKS][0], CHECK_ID: "missing"},
        {**read[CHECKS][0], CHECK_ID: "a"},
    ]


def test_mixed_checks(
    owner_request: OwnerRequest, decisions: DecisionClient, spaces: dict[str, str]
) -> None:
    """Два отказа по разным причинам не отменяют чтение. Причины совпадают с проверками по одному."""
    actor, body = owner_request
    body[CHECKS] = mixed_checks(actor, spaces["shared"])
    response = decisions.check(actor, body)
    assert response.status_code == httpx.codes.OK
    outcomes = response.json()[OUTCOMES]
    assert [entry["allow"] for entry in outcomes] == [False, True, False, True]
    compare_individual(decisions, actor, body, outcomes)


def compare_individual(
    decisions: DecisionClient,
    actor: model.Actor,
    body: Payload,
    outcomes: list[Payload],
) -> None:
    """Повторяет каждое действие с тем же check_id и свежим request_id."""
    for check, outcome in zip(body[CHECKS], outcomes, strict=True):
        single = {**body, CHECKS: [check], fields.REQUEST_ID_FIELD: str(uuid4())}
        standalone = decisions.check(actor, single)
        assert standalone.status_code == httpx.codes.OK
        assert standalone.json()[OUTCOMES] == [outcome]


def test_viewer_record_batch(
    actors: dict[model.Role, model.Actor],
    foreign_records: tuple[str, str],
    decisions: DecisionClient,
) -> None:
    """Зритель читает обе чужие записи в shared, но не может остановить напоминание.

    Ожидаются 200 OK и allow, deny, allow. Перестановка меняет только порядок,
    каждый результат с объяснением совпадает с отдельной проверкой.
    """
    viewer = actors[model.Role.VIEWER]
    checks = viewer_checks(foreign_records)
    body = model.decision_batch(viewer, checks)
    outcomes = viewer_results(decisions, viewer, body)
    assert_viewer_outcomes(outcomes)
    compare_individual(decisions, viewer, body, outcomes)
    reordered = model.decision_batch(viewer, move_first_to_end(checks))
    assert viewer_results(decisions, viewer, reordered) == move_first_to_end(outcomes)


def move_first_to_end(entries: list[Payload]) -> list[Payload]:
    """Переносит чтение заметки после двух действий с напоминанием."""
    return entries[1:] + entries[:1]


def assert_viewer_outcomes(outcomes: list[Payload]) -> None:
    """Отказ относится только к остановке напоминания."""
    for outcome, allowed in zip(outcomes, (True, False, True), strict=True):
        reason = (
            model.DecisionReasonCode.ALLOWED_VIA_FGA_RELATION
            if allowed
            else model.DecisionReasonCode.DENIED_BY_FGA_RELATION
        )
        verify.assert_decision_result(outcome, allowed, (reason,))


def viewer_checks(foreign_records: tuple[str, str]) -> list[Payload]:
    """Чтение и остановка относятся к одному напоминанию."""
    note, reminder = foreign_records
    return [
        model.decision_check("read-note", cases.READ, fields.ResourceType.NOTE, note),
        model.decision_check(
            "stop-reminder", cases.STOP, fields.ResourceType.REMINDER, reminder
        ),
        model.decision_check(
            "read-reminder", cases.READ, fields.ResourceType.REMINDER, reminder
        ),
    ]


def viewer_results(
    decisions: DecisionClient, viewer: model.Actor, body: Payload
) -> list[Payload]:
    """Сверяет порядок клиентских идентификаторов после каждой перестановки."""
    response = decisions.check(viewer, body)
    assert response.status_code == httpx.codes.OK
    outcomes: list[Payload] = response.json()[OUTCOMES]
    assert [entry[CHECK_ID] for entry in outcomes] == [
        check[CHECK_ID] for check in body[CHECKS]
    ]
    return outcomes


@pytest.mark.parametrize(("problem", "message", "stage"), cases.INVALID_BATCHES)
def test_invalid_batch(  # noqa: WPS211 — HTTP, очередь и история проверяются независимо
    problem: str,
    message: str,
    stage: str,
    owner_request: OwnerRequest,
    decisions: DecisionClient,
    postgres_client: PostgresClient,
    auth_service_error_messages_from_rabbitmq: QueueMessage,
) -> None:
    """Невалидный набор отклоняется целиком с указанием первого пути, аудитом и без записи в БД."""
    actor, body = owner_request
    invalid_batch(body, problem)
    response = decisions.check(actor, body)
    verify.assert_invalid_response(response, body[fields.REQUEST_ID_FIELD], message)
    with auth_service_error_messages_from_rabbitmq as raw:
        verify.assert_failed_decision(
            raw,
            response,
            body[fields.REQUEST_ID_FIELD],
            code="invalid_request",
            stage=stage,
        )
    assert not postgres_client.fetch_all(
        "SELECT 1 FROM auth.decisions WHERE request_id=%s",
        (UUID(body[fields.REQUEST_ID_FIELD]),),
    )


def invalid_batch(body: Payload, problem: str) -> None:
    """Меняет одно ограничение набора, оставляя остальные данные корректными."""
    checks = body[CHECKS]
    check = checks[0]
    if problem == "legacy":
        body.pop(CHECKS)
        body.update(action=check["action"], resource=check["resource"])
    elif problem.isdecimal():
        body[CHECKS] = repeated_reads(check, int(problem))
    elif problem == "mask":
        checks.append({**check, CHECK_ID: "bad", "action": {"name": "update"}})
    else:
        checks.append({**check, CHECK_ID: problem})
