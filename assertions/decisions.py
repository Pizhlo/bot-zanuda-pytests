"""Проверки ответов decisions/check, истории решений в PostgreSQL и аудита ошибок в RabbitMQ."""

import re
from operator import itemgetter
from uuid import UUID

import httpx

from src.common import audit, fields
from src.models.decision import DecisionPayload as Payload
from src.models.decision import DecisionReasonCode
from src.storages.postgres_client import PostgresClient


def assert_decision(
    response: httpx.Response,
    body: Payload,
    allowed: bool,
    *codes: DecisionReasonCode,
) -> Payload:
    """Проверяет HTTP 200 OK для одного действия и возвращает тело ответа.

    Сверяет request_id, решение, причины и метаданные, проверяет, что decision_id
    содержит ненулевой UUID. Корректным результатом может быть как allow, так и deny.
    """
    assert response.status_code == httpx.codes.OK, response.text
    decision: Payload = response.json()

    assert decision[fields.REQUEST_ID_FIELD] == body[fields.REQUEST_ID_FIELD]
    assert UUID(decision[fields.DECISION_ID_FIELD]).int > 0

    assert_single_result(decision, body, allowed, codes)
    assert_decision_meta(decision[fields.META_FIELD], body)
    return decision


def assert_single_result(
    decision: Payload,
    body: Payload,
    allowed: bool,
    codes: tuple[DecisionReasonCode, ...],
) -> None:
    """Проверяет, что единственному действию соответствует один результат с тем же check_id.

    Сверяет решение и причины с ожиданиями. Поля allow и result должны находиться
    только внутри элемента results.
    """
    assert set(decision) == {
        fields.REQUEST_ID_FIELD,
        fields.DECISION_ID_FIELD,
        fields.RESULTS_FIELD,
        fields.META_FIELD,
    }
    outcomes = decision[fields.RESULTS_FIELD]
    assert len(outcomes) == len(body[fields.CHECKS_FIELD]) == 1
    outcome = outcomes[0]
    assert set(outcome) == {
        fields.CHECK_ID_FIELD,
        fields.RESULT_FIELD,
        fields.ALLOW_FIELD,
        fields.REASONS_FIELD,
    }
    assert (
        outcome[fields.CHECK_ID_FIELD]
        == body[fields.CHECKS_FIELD][0][fields.CHECK_ID_FIELD]
    )
    assert_decision_result(outcome, allowed, codes)


def assert_decision_result(
    decision: Payload, allowed: bool, codes: tuple[DecisionReasonCode, ...]
) -> None:
    """Сверяет поля allow и result с ожидаемым решением и проверяет порядок кодов причин.

    Если причины запрошены в сценарии, у каждой должно быть непустое сообщение.
    При пустом списке ожидаемых кодов массив reasons должен быть пустым.
    """
    assert decision[fields.ALLOW_FIELD] is allowed
    expected_result = "allow" if allowed else "deny"
    assert decision[fields.RESULT_FIELD] == expected_result

    reasons = decision[fields.REASONS_FIELD]
    assert [reason["code"] for reason in reasons] == list(codes)
    assert all(reason[fields.MESSAGE_FIELD].strip() for reason in reasons)


def assert_decision_meta(meta: Payload, body: Payload) -> None:
    """Проверяет общие метаданные пакетного решения.

    Сверяет пользователя с запросом, проверяет формат версии политики Casbin
    и наличие идентификатора модели OpenFGA. Время вычисления в миллисекундах
    должно быть целым и неотрицательным.
    """
    assert set(meta) == {
        fields.SUBJECT_FIELD,
        fields.POLICY_VERSION_FIELD,
        fields.AUTHORIZATION_MODEL_ID_FIELD,
        "latency_ms",
    }
    assert meta[fields.SUBJECT_FIELD] == "user:{id}".format_map(
        body[fields.SUBJECT_FIELD]
    )
    duration = meta["latency_ms"]
    assert re.fullmatch(
        r"casbin:sha256:[0-9a-f]{64}", meta[fields.POLICY_VERSION_FIELD]
    )
    assert meta[fields.AUTHORIZATION_MODEL_ID_FIELD]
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
    """Сверяет событие об ошибке из RabbitMQ с HTTP-ответом и ожидаемым этапом сбоя.

    Проверяет request_id, код и текст ошибки, а также отсутствие decision_id
    в контексте события.
    """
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
    body: Payload,
    expected: dict[str, object],
    responses: tuple[Payload, Payload],
) -> None:
    """Проверяет историю двух запросов на чтение пространства с одним request_id.

    По каждому decision_id сверяет пользователя и пространство с запросом,
    решение, коды причин и отношение — с ожиданиями сценария. Версию политики Casbin
    и идентификатор модели OpenFGA берёт из соответствующего HTTP-ответа.
    """
    expected_rows = [
        {
            **expected,
            "subject_id": UUID(body[fields.SUBJECT_FIELD][fields.ID_FIELD]),
            "checked_object": "space:{id}".format_map(
                body[fields.CHECKS_FIELD][0][fields.RESOURCE_FIELD]
            ),
            fields.DECISION_ID_FIELD: UUID(response[fields.DECISION_ID_FIELD]),
            "policy_version": response[fields.META_FIELD][fields.POLICY_VERSION_FIELD],
            "authorization_model_id": response[fields.META_FIELD][
                fields.AUTHORIZATION_MODEL_ID_FIELD
            ],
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
    decision: Payload,
    body: Payload,
    allowed: bool,
    postgres: PostgresClient,
) -> None:
    """Проверяет решения о праве чтения одного пространства для всего пакета.

    Сопоставляет количество и порядок check_id в запросе, HTTP-ответе и единственной
    записи истории. Для каждого действия ожидает заданное решение, пустой массив
    причин в ответе и сохранённую причину в PostgreSQL.
    """
    stored = saved_batch_checks(postgres, body, decision)
    for requested, outcome, saved in zip(
        body[fields.CHECKS_FIELD], decision[fields.RESULTS_FIELD], stored, strict=True
    ):
        assert_decision_result(outcome, allowed, ())
        assert (
            requested[fields.CHECK_ID_FIELD]
            == outcome[fields.CHECK_ID_FIELD]
            == saved[fields.CHECK_ID_FIELD]
        )
        assert_saved_item(saved, requested, outcome, allowed)


def assert_saved_item(
    saved: Payload, requested: Payload, outcome: Payload, allowed: bool
) -> None:
    """Проверяет сохранённый результат одной проверки права чтения пространства.

    Сверяет действие и ресурс с запросом, а решение — с HTTP-ответом. В PostgreSQL
    проверяет отношение can_view, объект space с запрошенным UUID и код единственной
    причины. Текст причины должен содержать идентификатор объекта в формате space:<UUID>.
    """
    assert {key: saved[key] for key in requested} == requested
    assert saved[fields.RESULT_FIELD] == outcome[fields.RESULT_FIELD]
    expected = (
        DecisionReasonCode.ALLOWED_VIA_FGA_RELATION
        if allowed
        else DecisionReasonCode.DENIED_BY_FGA_RELATION
    )
    reasons = saved[fields.REASONS_FIELD]
    assert len(reasons) == 1 and reasons[0]["code"] == expected
    assert (saved["checked_relation"], saved["checked_object"]) == (
        "can_view",
        "space:{id}".format_map(requested[fields.RESOURCE_FIELD]),
    )
    assert saved["checked_object"] in reasons[0][fields.MESSAGE_FIELD]


def saved_batch_checks(
    postgres: PostgresClient, body: Payload, decision: Payload
) -> list[Payload]:
    """Получает из PostgreSQL сохранённые результаты пакетной проверки.

    Проверяет, что по request_id найдена ровно одна запись. Сверяет пользователя
    с запросом, а decision_id, версию политики Casbin и идентификатор модели
    OpenFGA — с HTTP-ответом. Возвращает массив checks из найденной записи.
    """
    assert set(decision) == {
        fields.REQUEST_ID_FIELD,
        fields.DECISION_ID_FIELD,
        fields.RESULTS_FIELD,
        fields.META_FIELD,
    }
    assert decision[fields.REQUEST_ID_FIELD] == body[fields.REQUEST_ID_FIELD]
    assert_decision_meta(decision[fields.META_FIELD], body)
    rows = postgres.fetch_all(
        "SELECT decision_id, subject_id, policy_version, authorization_model_id, checks "
        "FROM auth.decisions WHERE request_id=%s",
        (body[fields.REQUEST_ID_FIELD],),
    )
    assert len(rows) == 1
    row = rows[0]
    assert (
        row[fields.DECISION_ID_FIELD],
        row["subject_id"],
        row["policy_version"],
        row["authorization_model_id"],
    ) == (
        UUID(decision[fields.DECISION_ID_FIELD]),
        UUID(body[fields.SUBJECT_FIELD][fields.ID_FIELD]),
        decision[fields.META_FIELD][fields.POLICY_VERSION_FIELD],
        decision[fields.META_FIELD][fields.AUTHORIZATION_MODEL_ID_FIELD],
    )
    stored: list[Payload] = row["checks"]
    return stored
