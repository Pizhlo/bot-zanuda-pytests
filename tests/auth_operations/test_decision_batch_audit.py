"""Проверки пакетных решений по HTTP-ответу, истории PostgreSQL и единственному событию RabbitMQ."""

import json

import httpx

from assertions import decision_batch
from parameters.auth_service import decisions as cases
from src.common import fields
from src.models import decision as model
from src.models.decision import DecisionReasonCode as Reason
from src.models.space import SpaceType
from src.storages.postgres_client import PostgresClient
from tests.fixtures.decision_spaces import SpaceOwners
from tests.fixtures.decisions import DecisionClient
from tests.fixtures.rabbitmq import AuditStream


def test_hundred_mixed_spaces(
    observed_decisions: DecisionClient,
    actors: dict[model.Role, model.Actor],
    hundred_spaces: SpaceOwners,
    postgres_client: PostgresClient,
    audit_stream: AuditStream,
) -> None:
    """Проверяет право пользователя удалить каждое из 100 разных общих пространств.

    В одном ответе HTTP 200 OK ожидаются 43 allow для своих пространств и 57 deny
    для чужих. На границе порций OpenFGA позиции 49–52 дают allow, deny, allow, deny.
    Последнее пространство принадлежит пользователю, поэтому ожидается allow.

    Порядок, решения и причины должны совпасть в ответе и истории. В RabbitMQ ожидается
    одно событие с итоговыми счётчиками и результатом для каждого check_id.
    """
    caller = actors[model.Role.OWNER]
    expected = [
        (True, Reason.ALLOWED_VIA_FGA_RELATION)
        if owner_id == caller.user_id
        else (False, Reason.DENIED_BY_FGA_RELATION)
        for _, owner_id in hundred_spaces
    ]
    body = model.decision_batch(caller, space_checks(hundred_spaces))
    response = observed_decisions.check(caller, body)
    assert_observed_batch(response, body, expected, postgres_client, audit_stream)


def test_admin_edits_viewer_and_owner(
    observed_decisions: DecisionClient,
    actors: dict[model.Role, model.Actor],
    spaces: dict[str, str],
    postgres_client: PostgresClient,
    audit_stream: AuditStream,
) -> None:
    """Проверяет, вправе ли администратор назначить роль редактора зрителю и владельцу общего пространства.

    В одном ответе HTTP 200 OK ожидаются allow для зрителя и deny с причиной
    protected_space_owner для владельца. Каждое решение должно сохраниться под своим
    check_id. В единственном событии аудита признак владельца должен относиться
    к тому же участнику, что и в запросе.
    """
    admin = actors[model.Role.ADMIN]
    body = model.decision_batch(admin, role_changes(actors, spaces[SpaceType.SHARED]))
    response = observed_decisions.check(admin, body)
    expected = [
        (True, Reason.ALLOWED_VIA_FGA_RELATION),
        (False, Reason.PROTECTED_SPACE_OWNER),
    ]
    assert_observed_batch(response, body, expected, postgres_client, audit_stream)


def space_checks(hundred_spaces: SpaceOwners) -> list[model.DecisionPayload]:
    """Формирует список проверок права удалить 100 разных общих пространств.

    Проверяет, что в исходных данных 100 уникальных UUID пространств, и назначает
    каждому действию отдельный check_id.
    """
    assert len({space_id for space_id, _ in hundred_spaces}) == cases.SPACE_COUNT
    return [
        model.decision_check(
            f"space-{index}",
            fields.Operation.DELETE,
            fields.ResourceType.SPACE,
            space_id,
        )
        for index, (space_id, _) in enumerate(hundred_spaces)
    ]


def role_changes(
    actors: dict[model.Role, model.Actor], shared: str
) -> list[model.DecisionPayload]:
    """Формирует две проверки права администратора назначить роль редактора.

    Первая относится к зрителю, вторая к владельцу того же общего пространства.
    Клиентские check_id owner-1 и owner-0 идут в порядке, обратном внутренней
    нумерации проверок владельца. Если перепутать идентификаторы, решения поменяются местами.
    """
    targets = (("owner-1", model.Role.VIEWER), ("owner-0", model.Role.OWNER))
    return [
        model.decision_check(
            check_id,
            cases.EDIT,
            cases.MEMBER,
            actors[role].user_id,
            action_attributes={fields.ROLE_FIELD: model.Role.EDITOR},
            resource_attributes={fields.SPACE_ID_FIELD: shared},
        )
        for check_id, role in targets
    ]


def assert_observed_batch(
    response: httpx.Response,
    body: model.DecisionPayload,
    expected: list[tuple[bool, Reason]],
    postgres: PostgresClient,
    audit_stream: AuditStream,
) -> None:
    """Проверяет HTTP 200 OK и сверяет решения и причины с историей PostgreSQL и ожиданиями сценария.

    Затем читает из RabbitMQ единственное событие запроса и проверяет его счётчики
    и сведения о каждом действии.
    """
    assert response.status_code == httpx.codes.OK, response.text
    decision = response.json()
    decision_batch.assert_history(postgres, body, decision, expected)
    with audit_stream() as raw:
        assert raw is not None
        decision_batch.assert_audit(
            json.loads(raw), decision, body, [allowed for allowed, _ in expected]
        )
