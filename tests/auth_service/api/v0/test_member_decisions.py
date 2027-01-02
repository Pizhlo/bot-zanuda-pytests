"""Проверки прав на добавление и удаление участников пространства и смену их ролей."""

from uuid import uuid4

import pytest

from assertions.decisions import (
    assert_decision,
    assert_failed_decision,
    assert_invalid_response,
)
from parameters.auth_service import decisions as decision_params
from parameters.auth_service import member_decisions as cases
from src.common import fields
from src.models.decision import (
    Actor,
    DecisionAttributes,
    DecisionReasonCode,
    Role,
    decision_request,
)
from src.models.space import SpaceType
from tests.fixtures.decisions import DecisionClient
from tests.fixtures.rabbitmq import QueueMessage

ACTION_AND_ROLE = ("action", "assigned")


@pytest.mark.parametrize("case", cases.membership_cases(), ids=str)
def test_manage_membership(
    case: cases.Membership,
    actors: dict[Role, Actor],
    spaces: dict[str, str],
    decisions: DecisionClient,
) -> None:
    """Проверяет права на добавление участника, смену его роли и удаление из пространства.

    Во всех случаях ожидается HTTP 200 OK. В общем пространстве владелец и администратор
    получают allow для участников, кроме владельца. Администратор может сменить собственную роль
    или удалить себя. Редактор, зритель и посторонний пользователь получают deny.
    В личном пространстве всем возвращается deny, включая владельца.
    """
    actor = actors[case.caller]
    body = decision_request(
        actor,
        case.action,
        decision_params.MEMBER,
        actors[case.target].user_id,
        action_attributes={fields.ROLE_FIELD: case.assigned} if case.assigned else {},
        resource_attributes={fields.SPACE_ID_FIELD: spaces[case.kind]},
    )
    code = (
        DecisionReasonCode.ALLOWED_VIA_FGA_RELATION
        if case.allowed
        else DecisionReasonCode.DENIED_BY_FGA_RELATION
    )
    assert_decision(decisions.check(actor, body), body, case.allowed, code)


@pytest.mark.parametrize("role", cases.MANAGERS)
@pytest.mark.parametrize("change", cases.MEMBERSHIP_ACTIONS, ids=str)
def test_protected_space_owner(
    role: Role,
    change: cases.RoleChange,
    actors: dict[Role, Actor],
    spaces: dict[str, str],
    decisions: DecisionClient,
) -> None:
    """Проверяет защиту владельца общего пространства при запросах от него самого и администратора.

    Для добавления владельца, смены его роли и удаления ожидается HTTP 200 OK с deny
    и причиной protected_space_owner. Сообщение должно указывать UUID владельца
    и пространства. Отказ действует для любой из назначаемых ролей.
    """
    actor = actors[role]
    owner = actors[Role.OWNER]
    body = decision_request(
        actor,
        change.action,
        decision_params.MEMBER,
        owner.user_id,
        action_attributes={fields.ROLE_FIELD: change.assigned}
        if change.assigned
        else {},
        resource_attributes={fields.SPACE_ID_FIELD: spaces[SpaceType.SHARED]},
    )
    response = assert_decision(
        decisions.check(actor, body),
        body,
        False,
        DecisionReasonCode.PROTECTED_SPACE_OWNER,
    )
    reasons = response[fields.RESULTS_FIELD][0][fields.REASONS_FIELD]
    assert reasons[0]["message"] == (
        f"Membership of user:{owner.user_id} cannot be changed because they own space:{spaces[SpaceType.SHARED]}"
    )


@pytest.mark.parametrize(ACTION_AND_ROLE, cases.MEMBERSHIP_ACTIONS)
@pytest.mark.parametrize(
    "kind", ["untyped", "conflicting", "unknown", SpaceType.SHARED]
)
def test_membership_unknown_target(  # noqa: WPS211 — сценарий и фикстуры стенда
    kind: str,
    action: str,
    assigned: Role | None,
    actors: dict[Role, Actor],
    spaces: dict[str, str],
    decisions: DecisionClient,
) -> None:
    """Проверяет права администратора на добавление, смену роли и удаление участника с неизвестным UUID.

    В известном общем пространстве для всех трёх действий ожидается HTTP 200 OK с allow.
    Если пространство неизвестно, его тип отсутствует или указаны оба типа,
    ожидается HTTP 200 OK с deny.
    """
    actor = actors[Role.ADMIN]
    body = decision_request(
        actor,
        action,
        decision_params.MEMBER,
        str(uuid4()),
        action_attributes={fields.ROLE_FIELD: assigned} if assigned else {},
        resource_attributes={fields.SPACE_ID_FIELD: spaces.get(kind) or str(uuid4())},
    )
    # Случайный UUID позволяет проверить полномочия администратора без регистрации участника.
    allowed = kind == SpaceType.SHARED
    code = (
        DecisionReasonCode.ALLOWED_VIA_FGA_RELATION
        if allowed
        else DecisionReasonCode.DENIED_BY_FGA_RELATION
    )
    assert_decision(decisions.check(actor, body), body, allowed, code)


@pytest.mark.parametrize(
    ("action", "attrs", "expected_message"), cases.INVALID_MEMBERSHIP_CASES
)
def test_invalid_membership_attributes(  # noqa: WPS211 — входные данные и фикстуры HTTP и RabbitMQ
    action: str,
    attrs: DecisionAttributes,
    expected_message: str,
    actors: dict[Role, Actor],
    spaces: dict[str, str],
    decisions: DecisionClient,
    auth_service_error_messages_from_rabbitmq: QueueMessage,
) -> None:
    """Проверяет, какие атрибуты владелец должен указать при управлении участниками общего пространства.

    Для добавления зрителя и смены его роли нужна допустимая роль. При удалении роль запрещена.
    Маска полей при добавлении недопустима. Ожидается HTTP 400 Bad Request с указанием
    нарушения и событие RabbitMQ об ошибке на этапе validate_request.
    """
    actor = actors[Role.OWNER]
    body = decision_request(
        actor,
        action,
        decision_params.MEMBER,
        actors[Role.VIEWER].user_id,
        action_attributes=attrs,
        resource_attributes={fields.SPACE_ID_FIELD: spaces[SpaceType.SHARED]},
    )
    response = decisions.check(actor, body)
    assert_invalid_response(response, body[fields.REQUEST_ID_FIELD], expected_message)

    with auth_service_error_messages_from_rabbitmq as message:
        assert_failed_decision(
            message,
            response,
            body[fields.REQUEST_ID_FIELD],
            code="invalid_request",
            stage="validate_request",
        )


@pytest.mark.parametrize(ACTION_AND_ROLE, cases.MEMBERSHIP_ACTIONS)
def test_admin_manages_another_admin(
    action: str,
    assigned: Role | None,
    actors: dict[Role, Actor],
    peer_admin_space: str,
    decisions: DecisionClient,
) -> None:
    """Проверяет права администратора общего пространства в отношении другого администратора.

    Оба пользователя имеют роль администратора в этом пространстве. Ожидается HTTP 200 OK
    с allow для добавления и смены роли на любую допустимую, а также для удаления без роли.
    """
    actor = actors[Role.ADMIN]
    body = decision_request(
        actor,
        action,
        decision_params.MEMBER,
        actors[Role.EDITOR].user_id,
        action_attributes={fields.ROLE_FIELD: assigned} if assigned else {},
        resource_attributes={fields.SPACE_ID_FIELD: peer_admin_space},
    )
    assert_decision(
        decisions.check(actor, body),
        body,
        True,
        DecisionReasonCode.ALLOWED_VIA_FGA_RELATION,
    )
