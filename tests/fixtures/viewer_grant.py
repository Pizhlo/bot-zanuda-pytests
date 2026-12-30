"""Временное право зрителя, которое тест может отозвать между двумя запросами."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial

import httpx

from assertions.decisions import assert_decision
from src.common import fields
from src.models.decision import Actor, DecisionPayload, DecisionReasonCode
from tests.fixtures.decisions import DecisionClient, relation, seeded_relations


@contextmanager
def viewer_grant(
    openfga: httpx.Client, actor: Actor, body: DecisionPayload
) -> Iterator[Callable[[], None]]:
    """Задаёт в OpenFGA тип общего пространства и роль зрителя для пользователя из сценария.

    Предоставляет функцию отзыва роли между запросами. При выходе из контекста
    удаляет оставшиеся связи тестового пространства.
    """
    resource = "space:{id}".format_map(
        body[fields.CHECKS_FIELD][0][fields.RESOURCE_FIELD]
    )
    viewer = relation(f"user:{actor.user_id}", "viewer", resource)
    with seeded_relations(openfga, [viewer, relation("user:*", "shared", resource)]):
        yield partial(revoke_role, openfga, viewer)


def revoke_role(openfga: httpx.Client, viewer: dict[str, str]) -> None:
    """Дожидается подтверждения удаления роли от реального OpenFGA."""
    openfga.post("write", json={"deletes": {"tuple_keys": [viewer]}}).raise_for_status()


def read_before_and_after_revocation(
    decisions: DecisionClient,
    openfga: httpx.Client,
    viewer: Actor,
    body: DecisionPayload,
) -> tuple[DecisionPayload, DecisionPayload]:
    """Проверяет, как отзыв роли зрителя влияет на право чтения общего пространства.

    Дважды отправляет один запрос с тем же request_id. После первого ответа
    дожидается подтверждения отзыва роли в OpenFGA. Ожидает HTTP 200 OK с allow
    до отзыва и HTTP 200 OK с deny после него. Возвращает тела обоих ответов в этом порядке.
    """
    with viewer_grant(openfga, viewer, body) as revoke:
        first = assert_decision(
            decisions.check(viewer, body),
            body,
            True,
            DecisionReasonCode.ALLOWED_VIA_FGA_RELATION,
        )
        revoke()
        second = assert_decision(
            decisions.check(viewer, body),
            body,
            False,
            DecisionReasonCode.DENIED_BY_FGA_RELATION,
        )
    return first, second
