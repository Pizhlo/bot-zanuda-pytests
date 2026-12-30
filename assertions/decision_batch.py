"""Проверки пакетных решений в HTTP-ответе, истории PostgreSQL и событии аудита RabbitMQ."""

from assertions import audit_delivery, decisions
from src.common import fields
from src.models.decision import DecisionPayload as Payload
from src.models.decision import DecisionReasonCode as Reason
from src.storages.postgres_client import PostgresClient


def assert_history(
    postgres: PostgresClient,
    body: Payload,
    decision: Payload,
    expected: list[tuple[bool, Reason]],
) -> None:
    """Сверяет результаты каждого действия в HTTP-ответе и истории решений в PostgreSQL.

    Проверяет, что количество и порядок элементов совпадают с запросом. Для каждого
    check_id сопоставляет оба результата с решением и причиной, заданными в сценарии.
    """
    stored = decisions.saved_batch_checks(postgres, body, decision)
    for check, outcome, saved, expectation in zip(
        body[fields.CHECKS_FIELD],
        decision[fields.RESULTS_FIELD],
        stored,
        expected,
        strict=True,
    ):
        assert_entry(
            check,
            outcome,
            saved,
            expectation,
            body[fields.SUBJECT_FIELD][fields.ID_FIELD],
        )


def assert_entry(
    check: Payload,
    outcome: Payload,
    saved: Payload,
    expectation: tuple[bool, Reason],
    caller: str,
) -> None:
    """Проверяет результат одного действия в HTTP-ответе и в PostgreSQL.

    Сверяет check_id с запросом, а решение, код и полный текст причины — с ожиданиями
    сценария. В истории также проверяет действие и ресурс со всеми атрибутами,
    объект и отношение OpenFGA.
    """
    check_id = check[fields.CHECK_ID_FIELD]
    allowed, reason = expectation
    evidence = expected_evidence(check, caller, reason)
    verdict = "allow" if allowed else "deny"
    assert outcome == {
        fields.CHECK_ID_FIELD: check_id,
        fields.RESULT_FIELD: verdict,
        fields.ALLOW_FIELD: allowed,
        fields.REASONS_FIELD: evidence[fields.REASONS_FIELD],
    }, check_id
    assert outcome[fields.ALLOW_FIELD] is allowed, check_id
    assert saved == {**check, **evidence, fields.RESULT_FIELD: verdict}, check_id


def expected_evidence(check: Payload, caller: str, reason: Reason) -> Payload:
    """Формирует ожидаемые объект и отношение OpenFGA, код и текст причины решения.

    Для удаления берёт пространство из самого ресурса, для смены роли — из атрибутов
    участника. Код причины задаёт сценарий. При защите владельца в объяснении
    должны быть указаны и участник, и его пространство.
    """
    resource = check[fields.RESOURCE_FIELD]
    if resource[fields.TYPE_FIELD] == fields.ResourceType.SPACE:
        checked = "space:{id}".format_map(resource)
        relation = "can_delete"
    else:
        checked = "space:{space_id}".format_map(resource[fields.ATTRIBUTES_FIELD])
        relation = "can_manage_members"

    if reason == Reason.PROTECTED_SPACE_OWNER:
        message = f"Membership of user:{resource[fields.ID_FIELD]} cannot be changed because they own {checked}"
    else:
        verb = "allowed" if reason == Reason.ALLOWED_VIA_FGA_RELATION else "denied"
        message = f'OpenFGA {verb} relation "{relation}" on {checked} for user:{caller}'
    return {
        "checked_object": checked,
        "checked_relation": relation,
        fields.REASONS_FIELD: [{"code": reason, fields.MESSAGE_FIELD: message}],
    }


def assert_audit(
    event: Payload, decision: Payload, body: Payload, allowed: list[bool]
) -> None:
    """Проверяет итоговое событие аудита пакетного запроса.

    Сверяет request_id, decision_id и пользователя с HTTP-ответом, а число проверок,
    разрешений и отказов — с ожиданиями сценария. Проверяет порядок действий,
    их идентификаторы, ресурсы и решения в событии.
    """
    audit_delivery.assert_completed(event, decision)
    context = event["context"]
    assert context["checks_count"] == len(allowed)
    assert context["allowed_count"] == sum(allowed)
    assert context["denied_count"] == allowed.count(False)
    assert context["subject"] == decision[fields.META_FIELD][fields.SUBJECT_FIELD]
    for check, detail, expected in zip(
        body[fields.CHECKS_FIELD], context[fields.CHECKS_FIELD], allowed, strict=True
    ):
        assert_detail(detail, check, expected)


def assert_detail(detail: Payload, check: Payload, expected: bool) -> None:
    """Проверяет сведения об одном действии в событии аудита.

    Сверяет check_id и ресурс с запросом, а решение — с ожидаемым результатом.
    При проверке права изменить роль участника дополнительно сверяет его
    идентификатор и признак владения пространством.
    """
    verdict = "allow" if expected else "deny"
    assert detail[fields.CHECK_ID_FIELD] == check[fields.CHECK_ID_FIELD]
    assert detail["decision"] == verdict
    resource = check[fields.RESOURCE_FIELD]
    assert detail["resource"] == "{type}:{id}".format_map(resource)
    if resource[fields.TYPE_FIELD] == "member":
        assert detail["target_user_id"] == resource[fields.ID_FIELD]
        assert detail["target_is_owner"] is (not expected)
