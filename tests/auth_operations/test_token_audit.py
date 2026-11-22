"""Проверки аудита при отказе в фильтрации заметок из-за невалидного JWT."""

import httpx
import pytest

from assertions.auth_service import assert_local_audit, assert_request_audit
from parameters.auth_service.request_audit import validation_failure
from src.api_clients.auth_service import AuthServiceV0APIClient
from src.common import audit
from tests.fixtures.rabbitmq import AuditStream
from tests.fixtures.service_log import ServiceLog

BODY_REQUEST_ID = "a0eab946-f102-4bd6-aedf-56adcd063766"


@pytest.mark.parametrize("cause", ("token is malformed", "token signature is invalid"))
def test_invalid_signature_or_format(
    cause: str,
    login: str,
    auth_service_v0_api_client: AuthServiceV0APIClient,
    audit_stream: AuditStream,
    main_log: ServiceLog,
) -> None:
    """Тест проверяет, можно ли по аудиту отличить ошибку формата JWT от ошибки подписи.

    В обоих случаях клиент запрашивает фильтрацию заметок и должен получить 401 Unauthorized
    с сообщением «invalid token». В RabbitMQ ожидается одно событие операции politics.filter_notes
    с кодом AUTH_TOKEN_INVALID на этапе authenticate. Причина в журнале и в сообщении должна
    зависеть от того, как повреждён токен.

    - Если клиент передал только подпись JWT, ожидается «token is malformed».
    - Если клиент изменил подпись, сохранив все три части JWT, ожидается «token signature is invalid».

    В теле намеренно передан другой request_id. Фильтрация не использует это поле,
    поэтому и журнал, и RabbitMQ должны сохранить X-Request-ID из заголовка.
    Текст токена не должен попадать в аудит.
    """
    token = invalid_token(login, cause)
    response = auth_service_v0_api_client.filter_notes(
        token=token, body={"request_id": BODY_REQUEST_ID}
    )
    assert response.request.headers["X-Request-ID"] != BODY_REQUEST_ID

    assert response.status_code == httpx.codes.UNAUTHORIZED
    assert response.json() == {"error": "invalid token"}
    event = validation_failure(
        audit.Operation.POLITICS_FILTER_NOTES,
        audit.ErrorCode.AUTH_TOKEN_INVALID,
        audit.TOKEN_VERIFICATION_FAILED,
    ).model_copy(update={"cause": cause})
    with audit_stream() as raw:
        assert_request_audit(raw, event, response, token)
    output = main_log.wait(
        response.request.headers["X-Request-ID"], 'msg="audit event"', count=2
    )
    if token in output or login in output:
        pytest.fail("В локальный журнал попал JWT")
    assert BODY_REQUEST_ID not in output
    assert_local_audit(
        output, event.model_copy(update={"request_id": response.request.headers["X-Request-ID"]})
    )


def invalid_token(login: str, cause: str) -> str:
    """Готовит два варианта повреждённого JWT для проверки причин отказа.

    Если оставить только подпись, сервис отклонит токен при разборе. Чтобы проверить
    отказ из-за подписи, тест сохраняет структуру JWT и меняет первый символ подписи.
    """
    payload, _, signature = login.rpartition(".")
    if cause == "token is malformed":
        return signature
    replacement = "B" if signature.startswith("A") else "A"
    return f"{payload}.{replacement}{signature[1:]}"
