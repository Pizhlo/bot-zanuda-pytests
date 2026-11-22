"""Проверка выданных при входе прав при обращении к защищённым маршрутам."""

import json
import shlex
from dataclasses import replace

import httpx
import pytest

from assertions import auth_service, decision_log, decisions
from parameters.auth_service import request_audit, service_scope as cases
from src.api_clients.auth_service import AuthServiceV0APIClient
from src.common import audit, fields, ids
from src.models import decision, space
from tests.fixtures import decision_spaces, owner_request as owners, rabbitmq
from tests.fixtures import service_log as logs, service_scope as scopes

SCOPE_CASE = "scope_case"


@pytest.mark.parametrize(SCOPE_CASE, cases.DECISION_SCOPES)
def test_scope_decision(
    scope_token: str,
    owner_request: owners.OwnerRequest,
    auth_service_v0_api_client: AuthServiceV0APIClient,
    service_log: logs.ServiceLog | None,
) -> None:
    """Тест проверяет чтение пространства с разным регистром bot при выдаче и проверке JWT.

    Если имя права совпадает целиком, владелец получает решение allow по связи OpenFGA.
    В журнале ожидается единственное завершённое решение с тем же UUID.
    """
    actor, body = owner_request
    response = auth_service_v0_api_client.check_decision(
        scope_token, actor.telegram_id, body
    )
    granted = decisions.assert_decision(
        response, body, True, decision.DecisionReasonCode.ALLOWED_VIA_FGA_RELATION
    )
    if service_log is not None:
        decision_log.completed_for_decision(service_log, granted, scope_token)


def filter_personal_note(api: AuthServiceV0APIClient, token: str) -> httpx.Response:
    """Запрашивает собственную заметку, чтобы отказ в доступе к чужой записи не скрыл ошибку JWT."""
    return api.filter_notes(
        token=token,
        body={
            fields.SPACE_ID_FIELD: ids.PERSONAL_SPACE_ID,
            fields.NOTE_IDS_FIELD: [ids.PERSONAL_NOTES[0]],
        },
        x_telegram_user_id=ids.PERSONAL_SPACE_OWNER_USER_ID,
    )


@pytest.mark.parametrize(
    SCOPE_CASE,
    (cases.MULTIPLE, cases.ORIGINAL),
    ids=("mixed-list", "registry-case-change"),
)
def test_scope_filter(
    service_log: logs.ServiceLog | None,
    scope_token: str,
    set_scopes: scopes.SetScopes,
    auth_service_v0_api_client: AuthServiceV0APIClient,
    audit_stream: rabbitmq.AuditStream,
) -> None:
    """Тест проверяет фильтрацию с несколькими правами и обязательным bot в разных позициях.

    В первом случае клиент меняет регистр и порядок при входе. Во втором после выдачи
    токена меняется только регистр прав в БД. Оба JWT должны дать владельцу чтение
    и редактирование заметки без сообщения об ошибке.
    """
    set_scopes(["BoT", "ReAd"])
    response = filter_personal_note(auth_service_v0_api_client, scope_token)
    assert response.status_code == httpx.codes.OK
    assert response.json() == {
        fields.NOTES_FIELD: {
            ids.PERSONAL_NOTES[0]: {
                fields.CAN_READ_FIELD: True,
                fields.CAN_EDIT_FIELD: True,
            }
        }
    }
    with audit_stream() as raw:
        auth_service.assert_request_audit(raw, None, response, scope_token)
    assert_completed_request(
        service_log,
        response.request.headers["X-Request-ID"],
        audit.Operation.POLITICS_FILTER_NOTES,
        scope_token,
    )


@pytest.mark.parametrize(SCOPE_CASE, (cases.ALL_GRANTED,), ids=("omitted",))
def test_scope_update(
    scope_token: str,
    writer: decision_spaces.SpaceWriter,
    service_log: logs.ServiceLog | None,
    audit_stream: rabbitmq.AuditStream,
) -> None:
    """Тест проверяет синхронизацию общего пространства после входа без поля scope.

    Если в реестре записаны Read и BoT, оба права должны попасть в JWT в исходном виде.
    Сервис должен записать владельца, тип и отметку создания без ошибки аутентификации.
    """
    response = replace(writer, token=scope_token).create(
        writer.actors[decision.Role.OUTSIDER],
        writer.object_ids[0],
        space.SpaceType.SHARED,
    )
    assert response.status_code == httpx.codes.OK
    assert {entry["relation"] for entry in response.json()["written_tuples"]} == {
        "owner",
        "created",
        space.SpaceType.SHARED,
    }
    with audit_stream() as raw:
        auth_service.assert_request_audit(raw, None, response, scope_token)
    assert_completed_request(
        service_log,
        json.loads(response.request.content)[fields.REQUEST_ID_FIELD],
        audit.Operation.FGA_UPDATE_RESOURCE,
        scope_token,
    )


@pytest.mark.parametrize((SCOPE_CASE, "current"), cases.DENIED_SCOPES)
def test_scope_rejected(
    scope_token: str,
    current: list[str],
    set_scopes: scopes.SetScopes,
    auth_service_v0_api_client: AuthServiceV0APIClient,
    audit_stream: rabbitmq.AuditStream,
) -> None:
    """Тест проверяет отказ при отсутствии bot или отзыве любого выданного права.

    Клиент предъявляет тот же JWT после обновления реестра. Если осталось только похожее
    имя или удалено хотя бы одно право, ожидаются 401 и одно событие SERVICE_INVALID
    на этапе authenticate с транспортным UUID запроса фильтрации.
    """
    set_scopes(current)
    response = filter_personal_note(auth_service_v0_api_client, scope_token)
    assert response.status_code == httpx.codes.UNAUTHORIZED
    reason = "client does not have required scope"
    assert response.json() == {fields.ERROR_FIELD: reason}
    event = request_audit.rejected_client(audit.Operation.POLITICS_FILTER_NOTES, reason)
    with audit_stream() as raw:
        auth_service.assert_request_audit(raw, event, response, scope_token)


def assert_completed_request(
    log: logs.ServiceLog | None, request_id: str, operation: audit.Operation, token: str
) -> None:
    """Сверяет единственный итог с UUID защищённой операции, а не соседнего входа.

    При синхронизации UUID тела может отличаться от транспортного UUID записи started.
    Поэтому проверяется итог по идентификатору, выбранному для конкретного маршрута.
    """
    if log is None:
        return
    output = log.wait(request_id, "status=completed")
    auth_service.assert_no_credentials(output, "", token)
    events = [
        decision_log.log_fields(shlex.split(line), "=")
        for line in output.splitlines()
        if 'msg="audit event"' in line
        and request_id in line
        and "status=started" not in line
    ]
    assert len(events) == 1
    event = events[0]
    assert event[fields.REQUEST_ID_FIELD] == request_id
    assert (event["operation"], event["status"]) == (operation, audit.Status.COMPLETED)
    assert "stage:write_response" in event["context"]
    assert "error_code" not in event
