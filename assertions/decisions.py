"""Проверки публичного результата и объяснения решения."""

import re
from operator import itemgetter
from typing import Any
from uuid import UUID

import httpx

from src.common import audit, fields
from src.models.decision import DecisionReasonCode
from src.storages.postgres_client import PostgresClient


type Payload = dict[str, Any]
CHECKS_FIELD = "checks"
RESULTS_FIELD = "results"
CHECK_ID_FIELD = "check_id"
RESULT_FIELD = "result"
ALLOW_FIELD = "allow"
META = "meta"
POLICY_VERSION = "policy_version"
AUTHORIZATION_MODEL_ID = "authorization_model_id"


def assert_decision(
    response: httpx.Response,
    body: dict[str, Any],
    allowed: bool,
    *codes: DecisionReasonCode,
) -> dict[str, Any]:
    """Проверяет HTTP-ответ, исход решения и ресурс, к которому применены политики."""
    assert response.status_code == httpx.codes.OK, response.text
    decision: dict[str, Any] = response.json()

    assert decision[fields.REQUEST_ID_FIELD] == body[fields.REQUEST_ID_FIELD]
    assert UUID(decision[fields.DECISION_ID_FIELD]).int > 0

    assert_single_result(decision, body, allowed, codes)
    assert_decision_meta(decision[META], body)
    return decision


def assert_single_result(
    decision: dict[str, Any],
    body: dict[str, Any],
    allowed: bool,
    codes: tuple[DecisionReasonCode, ...],
) -> None:
    """Проверяет единственную пару check_id и результата без общих allow и result."""
    assert set(decision) == {"request_id", "decision_id", RESULTS_FIELD, META}
    assert len(decision[RESULTS_FIELD]) == len(body[CHECKS_FIELD]) == 1
    outcome = decision[RESULTS_FIELD][0]
    assert set(outcome) == {CHECK_ID_FIELD, RESULT_FIELD, ALLOW_FIELD, "reasons"}
    assert outcome[CHECK_ID_FIELD] == body[CHECKS_FIELD][0][CHECK_ID_FIELD]
    assert_decision_result(outcome, allowed, codes)


def assert_decision_result(
    decision: dict[str, Any], allowed: bool, codes: tuple[DecisionReasonCode, ...]
) -> None:
    """Сверяет оба представления исхода и упорядоченные причины с ожиданиями кейса."""
    assert decision[ALLOW_FIELD] is allowed
    expected_result = ALLOW_FIELD if allowed else "deny"
    assert decision[RESULT_FIELD] == expected_result

    reasons = decision["reasons"]
    assert [reason["code"] for reason in reasons] == list(codes)
    assert all(reason[fields.MESSAGE_FIELD].strip() for reason in reasons)


def assert_decision_meta(meta: dict[str, Any], body: dict[str, Any]) -> None:
    """Сверяет подтверждённого пользователя, общие версии и время вычисления."""
    assert set(meta) == {
        "subject",
        POLICY_VERSION,
        AUTHORIZATION_MODEL_ID,
        "latency_ms",
    }
    assert meta["subject"] == "user:{id}".format_map(body[fields.SUBJECT_FIELD])
    duration = meta["latency_ms"]
    assert re.fullmatch(r"casbin:sha256:[0-9a-f]{64}", meta[POLICY_VERSION])
    assert meta[AUTHORIZATION_MODEL_ID]
    assert (
        isinstance(duration, int) and not isinstance(duration, bool) and duration >= 0
    )


def assert_invalid_response(
    response: httpx.Response, request_id: str, message: str
) -> None:
    """Сверяет весь публичный ответ об ошибке валидации с UUID отправленного запроса."""
    assert response.status_code == httpx.codes.BAD_REQUEST, response.text
    assert response.json() == {
        "error_code": "invalid_request",
        fields.MESSAGE_FIELD: message,
        fields.REQUEST_ID_FIELD: request_id,
    }


def assert_failed_decision(
    message: bytes | None,
    response: httpx.Response,
    request_id: str,
    *,
    code: str,
    stage: str,
) -> None:
    """Связывает отказ HTTP с единственным событием ошибки RabbitMQ по UUID, причине и этапу."""
    assert response.json()["error_code"] == code
    assert message is not None
    event = audit.AuditMessage.model_validate_json(message)

    expected = {
        "service_name": audit.AUTH_SERVICE_NAME,
        "operation": "check_decision",
        "status": audit.Status.FAILED,
        "kind": audit.Kind.DOMAIN,
        "level": audit.Level.ERROR,
        fields.REQUEST_ID_FIELD: request_id,
        "error_code": code,
        fields.MESSAGE_FIELD: response.json()[fields.MESSAGE_FIELD],
        "user_id": None,
    }
    assert event.model_dump(include=set(expected)) == expected
    assert event.context and event.context[audit.STAGE_FIELD] == stage
    assert fields.DECISION_ID_FIELD not in event.context


def assert_saved_reads(
    postgres: PostgresClient,
    body: dict[str, Any],
    expected: dict[str, object],
    responses: tuple[dict[str, Any], dict[str, Any]],
) -> None:
    """Сравнивает строки обеих попыток с ожиданиями кейса по их отдельным decision_id."""
    expected_rows = [
        {
            **expected,
            "subject_id": UUID(body[fields.SUBJECT_FIELD][fields.ID_FIELD]),
            "checked_object": "space:{id}".format_map(
                body[CHECKS_FIELD][0][fields.RESOURCE_FIELD]
            ),
            fields.DECISION_ID_FIELD: UUID(response[fields.DECISION_ID_FIELD]),
            POLICY_VERSION: response[META][POLICY_VERSION],
            AUTHORIZATION_MODEL_ID: response[META][AUTHORIZATION_MODEL_ID],
        }
        for response in responses
    ]
    rows = postgres.fetch_all(
        "SELECT decision_id, subject_id, item->>'result' AS result, "
        "ARRAY(SELECT reason->>'code' FROM jsonb_array_elements(item->'reasons') AS reason) AS reason_codes, "
        "item->>'checked_object' AS checked_object, item->>'checked_relation' AS checked_relation, policy_version, authorization_model_id "
        "FROM auth.decisions CROSS JOIN LATERAL jsonb_array_elements(checks) item WHERE request_id = %s ORDER BY decision_id",
        (body[fields.REQUEST_ID_FIELD],),
    )
    assert rows == sorted(expected_rows, key=itemgetter(fields.DECISION_ID_FIELD))


def assert_batch_reads(
    decision: dict[str, Any],
    body: dict[str, Any],
    allowed: bool,
    postgres: PostgresClient,
) -> None:
    """Сопоставляет весь упорядоченный HTTP-ответ с одной строкой PostgreSQL по UUID запроса."""
    stored = saved_batch_checks(postgres, body, decision)
    for requested, outcome, saved in zip(
        body[CHECKS_FIELD], decision[RESULTS_FIELD], stored, strict=True
    ):
        assert_decision_result(outcome, allowed, ())
        assert (
            requested[CHECK_ID_FIELD]
            == outcome[CHECK_ID_FIELD]
            == saved[CHECK_ID_FIELD]
        )
        assert_saved_item(saved, requested, outcome)


def assert_saved_item(saved: Payload, requested: Payload, outcome: Payload) -> None:
    """Проверяет исходное действие, объект и полное объяснение скрытого результата."""
    assert {key: saved[key] for key in requested} == requested
    assert saved[RESULT_FIELD] == outcome[RESULT_FIELD]
    expected = (
        DecisionReasonCode.ALLOWED_VIA_FGA_RELATION
        if outcome[ALLOW_FIELD]
        else DecisionReasonCode.DENIED_BY_FGA_RELATION
    )
    reasons = saved["reasons"]
    assert len(reasons) == 1 and reasons[0]["code"] == expected
    assert saved["checked_object"] in reasons[0][fields.MESSAGE_FIELD]
    assert saved["checked_relation"] == "can_view"


def saved_batch_checks(
    postgres: PostgresClient, body: Payload, decision: Payload
) -> list[Payload]:
    """Связывает весь пакет с единственной строкой по request_id и decision_id."""
    assert set(decision) == {
        fields.REQUEST_ID_FIELD,
        fields.DECISION_ID_FIELD,
        RESULTS_FIELD,
        META,
    }
    assert decision[fields.REQUEST_ID_FIELD] == body[fields.REQUEST_ID_FIELD]
    assert_decision_meta(decision[META], body)
    rows = postgres.fetch_all(
        "SELECT decision_id, checks FROM auth.decisions WHERE request_id=%s",
        (body[fields.REQUEST_ID_FIELD],),
    )
    assert len(rows) == 1
    assert rows[0]["decision_id"] == UUID(decision[fields.DECISION_ID_FIELD])
    stored: list[Payload] = rows[0][CHECKS_FIELD]
    return stored
