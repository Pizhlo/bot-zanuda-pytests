"""Проверки событий о решениях в локальном журнале auth-service."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from assertions import decision_log
from assertions.decisions import assert_decision
from parameters.auth_service import decision_history as cases
from parameters.auth_service import decisions as actions
from src.common import fields
from src.models import decision as model
from tests.fixtures.decisions import DecisionClient
from tests.fixtures.operation_requests import operation_request, send_operation
from tests.fixtures.service_log import ServiceLog


@pytest.mark.parametrize(
    "case", cases.OPERATIONS, ids=lambda case: f"{case.kind}-{case.action}"
)
def test_completed_operation(  # noqa: WPS211 — HTTP, модель и журнал проверяются независимо
    case: cases.Operation,
    decisions: DecisionClient,
    main_log: ServiceLog,
    actors: dict[model.Role, model.Actor],
    spaces: dict[str, str],
    model_id: str,
) -> None:
    """Проверяет, как сервис записывает разрешённые действия владельца в локальный аудит.

    Для переименования пространства, создания заметки, смены роли зрителя и создания
    общего пространства ожидаются HTTP 200 OK с allow и одно событие на запрос.
    Для заметки и участника проверяемым объектом служит родительское пространство.

    В событии ожидаются решение и версии политик из ответа, время сервера и адрес
    клиента. В журнал не должны попасть токен и контрольное значение из тела запроса.
    """
    begin = datetime.now(UTC)
    body = operation_request(case, actors, spaces["shared"])
    decision = send_operation(decisions, actors[model.Role.OWNER], body, case)
    assert decision[fields.META_FIELD][fields.AUTHORIZATION_MODEL_ID_FIELD] == model_id
    event = decision_log.completed_for_decision(main_log, decision, decisions.token)
    decision_log.assert_operation_context(event, decision, body, case)
    decision_log.assert_server_origin(event, begin, datetime.now(UTC))


def test_first_personal_audit(
    decisions: DecisionClient,
    main_log: ServiceLog,
    actors: dict[model.Role, model.Actor],
) -> None:
    """Проверяет аудит права зарегистрированного пользователя создать первое личное пространство.

    У пользователя нет отношения has_personal_space. Ожидается HTTP 200 OK с allow
    и причиной first_personal_space. В журнале должны быть указаны тип personal,
    сам пользователь как объект проверки и отношение has_personal_space.
    """
    actor = actors[model.Role.OUTSIDER]
    body = model.decision_request(
        actor,
        fields.Operation.CREATE,
        fields.ResourceType.SPACE,
        str(uuid4()),
        resource_attributes={fields.SPACE_TYPE_FIELD: "personal"},
    )
    decision = assert_decision(
        decisions.check(actor, body),
        body,
        True,
        model.DecisionReasonCode.FIRST_PERSONAL_SPACE,
    )
    event = decision_log.completed_for_decision(main_log, decision, decisions.token)
    assert (
        event["space_type"],
        event["checked_object"],
        event["checked_relation"],
    ) == ("personal", f"user:{actor.user_id}", "has_personal_space")


@pytest.mark.parametrize("case", cases.DENIED_MEMBERS, ids=lambda case: case.role)
def test_denied_member_audit(
    case: cases.DeniedMember,
    decisions: DecisionClient,
    main_log: ServiceLog,
    actors: dict[model.Role, model.Actor],
    spaces: dict[str, str],
) -> None:
    """Проверяет аудит отказа в праве удалить владельца из общего пространства.

    Оба запроса возвращают HTTP 200 OK с deny. Для самого владельца причина —
    protected_space_owner, в журнале ожидается target_is_owner=true. Постороннему
    пользователю отказано в управлении участниками, поэтому target_is_owner отсутствует.
    В обоих событиях указан идентификатор владельца.
    """
    actor = actors[case.role]
    body = model.decision_request(
        actor,
        actions.REMOVE,
        actions.MEMBER,
        actors[model.Role.OWNER].user_id,
        resource_attributes={fields.SPACE_ID_FIELD: spaces["shared"]},
    )
    decision = assert_decision(
        decisions.check(actor, body), body, False, case.reason
    )
    event = decision_log.completed_for_decision(main_log, decision, decisions.token)
    assert event["target_user_id"] == actors[model.Role.OWNER].user_id
    assert event.get("target_is_owner") == case.owner_result
