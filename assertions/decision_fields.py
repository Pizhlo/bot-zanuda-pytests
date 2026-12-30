"""Проверки права редактировать ресурс в OpenFGA и разрешённых полей в Casbin."""

import httpx

from assertions.decisions import assert_decision
from src.common import fields
from src.models.decision import DecisionPayload, DecisionReasonCode


def assert_mask(
    response: httpx.Response,
    body: DecisionPayload,
    mask: list[str],
    forbidden: list[str],
) -> None:
    """Проверяет решение по всей маске редактирования и список полей в объяснении.

    При allow ожидает подтверждение права в OpenFGA и перечень запрошенных полей.
    При deny ожидает только причину forbidden_fields со списком запрещённых полей.
    В обоих случаях имена должны быть отсортированы и указаны без повторов.
    """
    if forbidden:
        label = "Forbidden"
        codes: tuple[DecisionReasonCode, ...] = (DecisionReasonCode.FORBIDDEN_FIELDS,)
    else:
        label = "Allowed"
        codes = (
            DecisionReasonCode.ALLOWED_VIA_FGA_RELATION,
            DecisionReasonCode.ALLOWED_FIELDS,
        )
    decision = assert_decision(response, body, not forbidden, *codes)[
        fields.RESULTS_FIELD
    ][0]
    if not forbidden:
        assert_update_relation(body, decision)
    expected_fields = ", ".join(sorted(set(forbidden or mask)))
    kind = body[fields.CHECKS_FIELD][0][fields.RESOURCE_FIELD][fields.TYPE_FIELD]
    assert (
        decision[fields.REASONS_FIELD][-1][fields.MESSAGE_FIELD]
        == f"{label} fields for {kind}:update: {expected_fields}"
    )


def assert_update_relation(body: DecisionPayload, decision: DecisionPayload) -> None:
    """Проверяет точный текст объяснения OpenFGA для разрешённого редактирования.

    В сообщении должны быть указаны пользователь и ресурс из запроса, а также
    отношение can_manage_space для пространства или can_update для записи.
    """
    target = body[fields.CHECKS_FIELD][0][fields.RESOURCE_FIELD]
    resource = "{type}:{id}".format_map(target)
    subject = "user:{id}".format_map(body[fields.SUBJECT_FIELD])
    relation = (
        "can_manage_space"
        if target[fields.TYPE_FIELD] == fields.ResourceType.SPACE
        else "can_update"
    )
    assert (
        decision[fields.REASONS_FIELD][0][fields.MESSAGE_FIELD]
        == f'OpenFGA allowed relation "{relation}" on {resource} for {subject}'
    )
