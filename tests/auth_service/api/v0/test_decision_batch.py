"""Проверки независимости решений одного пользователя и отклонения некорректных пакетов."""

from uuid import UUID, uuid4

import httpx
import pytest

from assertions import decisions as verify
from parameters.auth_service import decisions as cases
from src.common import fields
from src.models import decision, space
from src.models.decision import DecisionReasonCode as Reason
from src.storages.postgres_client import PostgresClient
from tests.fixtures.decisions import DecisionClient
from tests.fixtures.owner_request import OwnerRequest
from tests.fixtures.rabbitmq import QueueMessage


def repeated_reads(
    check: decision.DecisionPayload, count: int
) -> list[decision.DecisionPayload]:
    """Формирует заданное число проверок чтения одного ресурса с разными check_id."""
    return [
        {**check, fields.CHECK_ID_FIELD: f"owner-{index}"} for index in range(count)
    ]


@pytest.mark.parametrize("role", (decision.Role.OWNER, decision.Role.OUTSIDER))
def test_hundred_checks(
    actors: dict[decision.Role, decision.Actor],
    spaces: dict[str, str],
    decisions: DecisionClient,
    postgres_client: PostgresClient,
    role: decision.Role,
) -> None:
    """Проверяет, что сервис возвращает отдельное решение для каждого из 100 одинаковых действий.

    Каждая проверка права чтения одного общего пространства имеет свой check_id.
    В ответе HTTP 200 OK владелец получает 100 allow, посторонний пользователь —
    100 deny. Без options массивы reasons пусты, но причины всех решений сохраняются
    в единственной записи истории.
    """
    actor = actors[role]
    body = decision.decision_request(
        actor, cases.READ, fields.ResourceType.SPACE, spaces[space.SpaceType.SHARED]
    )
    body.pop(fields.OPTIONS_FIELD)
    body[fields.CHECKS_FIELD] = repeated_reads(body[fields.CHECKS_FIELD][0], 100)
    response = decisions.check(actor, body)
    assert response.status_code == httpx.codes.OK
    verify.assert_batch_reads(
        response.json(), body, role == decision.Role.OWNER, postgres_client
    )


def mixed_checks(space_id: str) -> list[decision.DecisionPayload]:
    """Формирует проверки изменения поля timestamp, чтения пространства и неизвестной заметки.

    Чтение пространства повторяется с check_id A и a, чтобы убедиться,
    что сервис различает идентификаторы по регистру.
    """
    return [
        decision.decision_check(
            "rename",
            fields.Operation.UPDATE,
            fields.ResourceType.SPACE,
            space_id,
            action_attributes={fields.FIELD_MASK_FIELD: ["timestamp"]},
        ),
        decision.decision_check("A", cases.READ, fields.ResourceType.SPACE, space_id),
        decision.decision_check(
            "missing", cases.READ, fields.ResourceType.NOTE, str(uuid4())
        ),
        decision.decision_check("a", cases.READ, fields.ResourceType.SPACE, space_id),
    ]


def test_mixed_checks(
    actors: dict[decision.Role, decision.Actor],
    spaces: dict[str, str],
    decisions: DecisionClient,
) -> None:
    """Проверяет, что два отказа по разным причинам не мешают владельцу читать общее пространство.

    В ответе HTTP 200 OK ожидаются независимые решения deny, allow, deny, allow.
    Поле timestamp запрещено политикой Casbin, а неизвестная заметка недоступна
    по отношению OpenFGA. Оба чтения пространства сохраняют свои check_id A и a.
    Решения и причины должны совпадать с результатами одиночных проверок.
    """
    owner = actors[decision.Role.OWNER]
    body = decision.decision_batch(owner, mixed_checks(spaces[space.SpaceType.SHARED]))
    outcomes = check_batch(decisions, owner, body)

    verify.assert_decision_result(outcomes[0], False, (Reason.FORBIDDEN_FIELDS,))
    verify.assert_decision_result(outcomes[1], True, (Reason.ALLOWED_VIA_FGA_RELATION,))
    verify.assert_decision_result(outcomes[2], False, (Reason.DENIED_BY_FGA_RELATION,))
    verify.assert_decision_result(outcomes[3], True, (Reason.ALLOWED_VIA_FGA_RELATION,))
    assert_matches_individual_checks(decisions, owner, body, outcomes)


def assert_matches_individual_checks(
    decisions: DecisionClient,
    actor: decision.Actor,
    body: decision.DecisionPayload,
    outcomes: list[decision.DecisionPayload],
) -> None:
    """Сравнивает каждый результат пакета с ответом на одиночную проверку того же действия.

    Для каждого действия отправляет отдельный запрос с новым request_id, сохраняя
    check_id и параметры исходного пакета. Ожидает HTTP 200 OK и полное совпадение
    результата, включая причины решения.
    """
    for check, outcome in zip(body[fields.CHECKS_FIELD], outcomes, strict=True):
        single = {
            **body,
            fields.CHECKS_FIELD: [check],
            fields.REQUEST_ID_FIELD: str(uuid4()),
        }
        standalone = decisions.check(actor, single)
        assert standalone.status_code == httpx.codes.OK, standalone.text
        assert standalone.json()[fields.RESULTS_FIELD] == [outcome]


def test_viewer_record_batch(
    actors: dict[decision.Role, decision.Actor],
    foreign_records: tuple[str, str],
    decisions: DecisionClient,
) -> None:
    """Проверяет права зрителя на чужую заметку и напоминание в общем пространстве.

    Зрителю разрешено читать обе записи, но запрещено останавливать напоминание.
    Ожидается HTTP 200 OK с решениями allow, deny, allow. Решения и причины совпадают
    с одиночными проверками и сохраняются при перестановке действий.
    """
    viewer = actors[decision.Role.VIEWER]
    checks = [
        decision.decision_check(
            "read-note", cases.READ, fields.ResourceType.NOTE, foreign_records[0]
        ),
        decision.decision_check(
            "stop-reminder",
            cases.STOP,
            fields.ResourceType.REMINDER,
            foreign_records[1],
        ),
        decision.decision_check(
            "read-reminder",
            cases.READ,
            fields.ResourceType.REMINDER,
            foreign_records[1],
        ),
    ]
    body = decision.decision_batch(viewer, checks)
    outcomes = check_batch(decisions, viewer, body)

    verify.assert_decision_result(outcomes[0], True, (Reason.ALLOWED_VIA_FGA_RELATION,))
    verify.assert_decision_result(outcomes[1], False, (Reason.DENIED_BY_FGA_RELATION,))
    verify.assert_decision_result(outcomes[2], True, (Reason.ALLOWED_VIA_FGA_RELATION,))
    assert_matches_individual_checks(decisions, viewer, body, outcomes)

    reordered = decision.decision_batch(
        viewer,
        [checks[1], checks[2], checks[0]],
    )
    assert check_batch(decisions, viewer, reordered) == [
        outcomes[1],
        outcomes[2],
        outcomes[0],
    ]


def check_batch(
    decisions: DecisionClient, actor: decision.Actor, body: decision.DecisionPayload
) -> list[decision.DecisionPayload]:
    """Отправляет пакет и возвращает список результатов из HTTP-ответа.

    Ожидает HTTP 200 OK и точное совпадение списка check_id с запросом по количеству,
    порядку и регистру символов.
    """
    response = decisions.check(actor, body)
    assert response.status_code == httpx.codes.OK, response.text
    outcomes: list[decision.DecisionPayload] = response.json()[fields.RESULTS_FIELD]
    assert [entry[fields.CHECK_ID_FIELD] for entry in outcomes] == [
        check[fields.CHECK_ID_FIELD] for check in body[fields.CHECKS_FIELD]
    ]
    return outcomes


@pytest.mark.parametrize(("problem", "message", "stage"), cases.INVALID_BATCHES)
def test_invalid_batch(  # noqa: WPS211 — HTTP, очередь и история проверяются независимо
    problem: str | int,
    message: str,
    stage: str,
    owner_request: OwnerRequest,
    decisions: DecisionClient,
    postgres_client: PostgresClient,
    auth_service_error_messages_from_rabbitmq: QueueMessage,
) -> None:
    """Проверяет, что сервис отклоняет весь пакет владельца и сообщает о первом нарушении.

    При неверном формате, недопустимом размере пакета или ошибке во втором действии
    ожидается HTTP 400 Bad Request
    с кодом invalid_request и точным указанием нарушения. В RabbitMQ должно поступить
    событие с этапом ошибки. В истории не должно быть решения даже для корректного
    первого действия.
    """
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


def invalid_batch(body: decision.DecisionPayload, problem: str | int) -> None:
    """Изменяет исходный запрос для проверки ошибки формата, размера пакета или второго действия.

    Число задаёт размер пакета. Строка выбирает специальный случай или служит
    некорректным либо повторным check_id.
    """
    checks = body[fields.CHECKS_FIELD]
    check = checks[0]
    if problem == "legacy":
        body.pop(fields.CHECKS_FIELD)
        body.update(
            {
                fields.ACTION_FIELD: check[fields.ACTION_FIELD],
                fields.RESOURCE_FIELD: check[fields.RESOURCE_FIELD],
            }
        )
    elif isinstance(problem, int):
        body[fields.CHECKS_FIELD] = repeated_reads(check, problem)
    elif problem == "nul":
        action = {
            fields.NAME_FIELD: fields.Operation.UPDATE,
            fields.ATTRIBUTES_FIELD: {fields.FIELD_MASK_FIELD: ["name", "na\x00me"]},
        }
        checks.append(
            {**check, fields.CHECK_ID_FIELD: "nul", fields.ACTION_FIELD: action}
        )
    elif problem == "mask":
        checks.append(
            {
                **check,
                fields.CHECK_ID_FIELD: "bad",
                fields.ACTION_FIELD: {fields.NAME_FIELD: fields.Operation.UPDATE},
            }
        )
    else:
        checks.append({**check, fields.CHECK_ID_FIELD: problem})
