"""Пакетные проверки через HTTP с наблюдением итогового события в RabbitMQ."""

import json

import httpx

from assertions import decision_batch
from parameters.auth_service import decisions as cases
from src.common import fields
from src.models import decision as model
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
    """Проверка права удаления 100 shared-пространств даёт 200 OK с 43 allow для своих и 57 deny для чужих.

    На позициях 49–52 ожидаются allow, deny, allow, deny. Последнее пространство принадлежит пользователю.
    Порядок и причины проверяются в ответе и JSONB, сводка в единственном событии.
    """
    caller = actors[model.Role.OWNER]
    allowed = [owner_id == caller.user_id for _, owner_id in hundred_spaces]
    body = model.decision_batch(caller, space_checks(hundred_spaces))
    response = observed_decisions.check(caller, body)
    assert_observed_batch(response, body, allowed, postgres_client, audit_stream)


def test_admin_edits_viewer_and_owner(
    observed_decisions: DecisionClient,
    actors: dict[model.Role, model.Actor],
    spaces: dict[str, str],
    postgres_client: PostgresClient,
    audit_stream: AuditStream,
) -> None:
    """Администратор shared назначает роль editor зрителю и владельцу в одном запросе.

    HTTP 200 OK содержит allow для зрителя и deny с protected_space_owner для владельца.
    Клиентские ID намеренно похожи на внутренние идентификаторы в обратном порядке.
    """
    admin = actors[model.Role.ADMIN]
    body = model.decision_batch(admin, role_changes(actors, spaces[SpaceType.SHARED]))
    response = observed_decisions.check(admin, body)
    assert_observed_batch(response, body, [True, False], postgres_client, audit_stream)


def space_checks(hundred_spaces: SpaceOwners) -> list[model.DecisionPayload]:
    """Каждому пространству соответствует свой идентификатор действия."""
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
    """Одинаковое действие над двумя разными участниками общего пространства."""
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
    allowed: list[bool],
    postgres: PostgresClient,
    audit_stream: AuditStream,
) -> None:
    """Подтверждает сообщение после сверки с HTTP и сохранённым набором."""
    assert response.status_code == httpx.codes.OK
    decision = response.json()
    decision_batch.assert_history(postgres, body, decision, allowed)
    with audit_stream() as raw:
        assert raw is not None
        decision_batch.assert_audit(json.loads(raw), decision, body, allowed)
