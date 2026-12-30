"""Сверка пакетного решения с графом теста, историей и одним событием RabbitMQ."""

from assertions import audit_delivery, decisions
from src.common import fields
from src.models.decision import DecisionPayload as Payload
from src.models.decision import DecisionReasonCode as Reason
from src.storages.postgres_client import PostgresClient

CHECKS = "checks"
CHECK_ID = "check_id"
REASONS = "reasons"


def assert_history(
    postgres: PostgresClient,
    body: Payload,
    decision: Payload,
    allowed: list[bool],
) -> None:
    """Проверяет исход и полную причину на каждой позиции, включая границу порций."""
    stored = decisions.saved_batch_checks(postgres, body, decision)
    for check, outcome, saved, expected in zip(
        body[CHECKS], decision["results"], stored, allowed, strict=True
    ):
        assert_entry(check, outcome, saved, expected, body["subject"]["id"])


def assert_entry(
    check: Payload, outcome: Payload, saved: Payload, expected: bool, caller: str
) -> None:
    """Сравнивает HTTP и JSONB с одним ожидаемым действием и его причиной."""
    evidence = expected_evidence(check, caller, expected)
    verdict = decisions.ALLOW_FIELD if expected else "deny"
    assert outcome == {
        CHECK_ID: check[CHECK_ID],
        "result": verdict,
        "allow": expected,
        REASONS: evidence[REASONS],
    }, check[CHECK_ID]
    assert outcome["allow"] is expected
    assert saved == {**check, **evidence, "result": verdict}, check[CHECK_ID]


def expected_evidence(check: Payload, caller: str, allowed: bool) -> Payload:
    """Удаление проверяется на самом пространстве, смена роли на пространстве участника."""
    resource = check[fields.RESOURCE_FIELD]
    target = resource["id"]
    if resource["type"] == fields.ResourceType.SPACE:
        checked = f"space:{target}"
        relation = "can_delete"
    else:
        checked = "space:{space_id}".format_map(resource["attributes"])
        relation = "can_manage_members"
    return {
        "checked_object": checked,
        "checked_relation": relation,
        REASONS: [expected_reason(allowed, relation, checked, caller, target)],
    }


def expected_reason(
    allowed: bool, relation: str, checked: str, caller: str, target: str
) -> Payload:
    """Обе цели доступны администратору, запрет связан только с владельцем."""
    if not allowed and relation == "can_manage_members":
        return {
            "code": Reason.PROTECTED_SPACE_OWNER,
            "message": f"Membership of user:{target} cannot be changed because they own {checked}",
        }
    verb = "allowed" if allowed else "denied"
    return {
        "code": Reason.ALLOWED_VIA_FGA_RELATION
        if allowed
        else Reason.DENIED_BY_FGA_RELATION,
        "message": f'OpenFGA {verb} relation "{relation}" on {checked} for user:{caller}',
    }


def assert_audit(
    event: Payload, decision: Payload, body: Payload, allowed: list[bool]
) -> None:
    """Проверяет итоговые счётчики и привязку сведений о владельце к каждому check_id."""
    audit_delivery.assert_completed(event, decision)
    context = event["context"]
    assert context["checks_count"] == len(allowed)
    assert context["allowed_count"] == sum(allowed)
    assert context["denied_count"] == allowed.count(False)
    assert context["subject"] == decision["meta"]["subject"]
    for check, detail, expected in zip(
        body[CHECKS], context[CHECKS], allowed, strict=True
    ):
        assert_detail(detail, check, expected)


def assert_detail(detail: Payload, check: Payload, expected: bool) -> None:
    """Сверяет цель дополнительной проверки с конкретным действием администратора."""
    verdict = decisions.ALLOW_FIELD if expected else "deny"
    assert detail[CHECK_ID] == check[CHECK_ID]
    assert detail["decision"] == verdict
    resource = check[fields.RESOURCE_FIELD]
    assert detail["resource"] == "{type}:{id}".format_map(resource)
    if resource["type"] == "member":
        assert detail["target_user_id"] == resource["id"]
        assert detail["target_is_owner"] is (not expected)
