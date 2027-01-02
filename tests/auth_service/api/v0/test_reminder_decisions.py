"""Проверки права остановить напоминание в общем или личном пространстве."""

import pytest

from assertions.record_decisions import assert_record_access
from parameters.auth_service import record_decisions as cases
from src.common import fields
from src.models.decision import Actor, Role
from tests.fixtures.decision_records import Records
from tests.fixtures.decisions import DecisionClient


@pytest.mark.parametrize(
    "records", [fields.ResourceType.REMINDER], indirect=True, scope="module"
)
@pytest.mark.parametrize("case", cases.STOP_REMINDER_CASES, ids=str)
def test_stop_reminder(
    case: cases.RecordCase,
    actors: dict[Role, Actor],
    records: Records,
    decisions: DecisionClient,
) -> None:
    """Проверяет право остановить напоминание с учётом авторства и связей в OpenFGA.

    Во всех случаях ожидается HTTP 200 OK. В общем пространстве автор, владелец,
    администратор и редактор получают allow. Зритель и посторонний пользователь получают deny для чужого
    напоминания. В личном пространстве право есть только у владельца.

    Подмена space_id не даёт доступа. Если у напоминания два родителя, allow возможен
    только для их общего владельца. При отсутствии записи, родителя или однозначного
    типа пространства ожидается deny.
    """
    actor = actors[case.actor]
    body = records.request(case, actor)
    response = decisions.check(actor, body)
    assert_record_access(response, body, case)
