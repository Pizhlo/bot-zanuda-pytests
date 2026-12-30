"""Проверки прав на заметки и напоминания с учётом авторства и типа пространства."""

from uuid import uuid4

import pytest

from assertions.decision_fields import assert_mask
from assertions.decisions import assert_decision
from assertions.record_decisions import assert_record_access
from parameters.auth_service import record_decisions as cases
from src.common import fields
from src.models.decision import Actor, DecisionReasonCode, Role, decision_request
from src.models.space import SpaceType
from tests.fixtures.decision_records import Records
from tests.fixtures.decisions import DecisionClient

record_kinds = pytest.mark.parametrize(
    "records",
    [fields.ResourceType.NOTE, fields.ResourceType.REMINDER],
    indirect=True,
    scope="module",
)


@record_kinds
@pytest.mark.parametrize("case", cases.RECORD_ACCESS_CASES, ids=str)
def test_record_access(
    case: cases.RecordCase,
    actors: dict[Role, Actor],
    records: Records,
    decisions: DecisionClient,
) -> None:
    """Проверяет права на чтение, редактирование и удаление заметки или напоминания.

    Сервис возвращает HTTP 200 OK и определяет доступ по связям OpenFGA, даже если
    в запросе указан другой space_id. В общем пространстве автор и владелец получают allow для всех
    трёх действий. Администратор и редактор могут читать и менять чужие записи,
    зритель может только читать. Остальные действия с чужими записями дают deny.

    В личном пространстве доступ есть только у владельца. Если у записи два родителя,
    allow возможен только для их общего владельца. Неизвестная запись, отсутствие
    родителя или однозначного типа пространства приводят к deny.
    """
    actor = actors[case.actor]
    body = records.request(case, actor)
    response = decisions.check(actor, body)
    assert_record_access(response, body, case)


@record_kinds
@pytest.mark.parametrize(("parent", "role", "allowed"), cases.RECORD_CREATION_CASES)
def test_create_record(  # noqa: WPS211 — родители, роли и фикстуры API
    parent: str,
    allowed: bool,
    role: Role,
    actors: dict[Role, Actor],
    records: Records,
    decisions: DecisionClient,
) -> None:
    """Проверяет право создать заметку или напоминание в указанном пространстве.

    В ответе HTTP 200 OK для общего пространства ожидается allow у владельца,
    администратора и редактора, для личного — только у владельца. В остальных
    случаях ожидается deny, в том числе при неизвестном пространстве или отсутствии
    однозначного типа. Причина должна содержать UUID родительского пространства.
    """
    actor = actors[role]
    parent_id = records.spaces.get(parent) or str(uuid4())
    body = decision_request(
        actor,
        fields.Operation.CREATE,
        records.kind,
        str(uuid4()),
        resource_attributes={fields.SPACE_ID_FIELD: parent_id},
    )

    response = decisions.check(actor, body)
    assert_decision(
        response,
        body,
        allowed,
        DecisionReasonCode.ALLOWED_VIA_FGA_RELATION
        if allowed
        else DecisionReasonCode.DENIED_BY_FGA_RELATION,
    )
    reasons = response.json()[fields.RESULTS_FIELD][0][fields.REASONS_FIELD]
    assert f"space:{parent_id}" in reasons[0]["message"]


@pytest.mark.parametrize(
    ("records", "mask", "forbidden"), cases.RECORD_FIELD_CASES, indirect=["records"]
)
@pytest.mark.parametrize("role", (Role.OWNER, Role.ADMIN, Role.EDITOR))
def test_record_field_policy(  # noqa: WPS211 — роль, маска и фикстуры
    role: Role,
    mask: list[str],
    forbidden: list[str],
    actors: dict[Role, Actor],
    records: Records,
    decisions: DecisionClient,
) -> None:
    """Проверяет, какие поля заметки и напоминания разрешено редактировать в общем пространстве.

    Для записей владельца он сам, администратор и редактор получают HTTP 200 OK
    с allow для title, а также для text у заметки и remind_at у напоминания.
    Служебное, неизвестное или неподходящее для типа записи поле даёт deny для всей маски. В причине перечислены разрешённые либо запрещённые
    поля без повторов.
    """
    actor = actors[role]
    body = decision_request(
        actor,
        fields.Operation.UPDATE,
        records.kind,
        records.ids[SpaceType.SHARED, Role.OWNER],
        action_attributes={fields.FIELD_MASK_FIELD: mask},
    )
    response = decisions.check(actor, body)
    assert_mask(response, body, mask, forbidden)
