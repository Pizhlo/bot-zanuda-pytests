"""Подготовка пользователей и связей пространств для проверки прав и синхронизации."""

from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from uuid import uuid4

import httpx
import pytest

from parameters.auth_service.decisions import SPACE_OWNERS
from src.api_clients.auth_service import AuthServiceV0APIClient
from src.common import fields
from src.models import decision, space as space_model
from tests.fixtures import decision_actors, decisions
from tests.fixtures.openfga import remove_resource_relations


type SpaceOwners = list[tuple[str, str]]
WRITE_LIMIT = 100


@dataclass
class SpaceWriter:
    """Отправляет синхронизацию для двух UUID и пользователей, принадлежащих одному тесту."""

    api: AuthServiceV0APIClient
    token: str
    actors: dict[decision.Role, decision.Actor]
    # Обе попытки записи принадлежат одному тесту.
    object_ids: tuple[str, str]

    def create(
        self, actor: decision.Actor, space_id: str, kind: space_model.SpaceType
    ) -> httpx.Response:
        """Отправляет resources/update с новым ключом идемпотентности для данной попытки записи."""
        body = {
            fields.REQUEST_ID_FIELD: str(uuid4()),
            fields.DECISION_ID_FIELD: str(uuid4()),
            "idempotency_key": str(uuid4()),
            fields.RESOURCE_FIELD: {
                fields.TYPE_FIELD: fields.ResourceType.SPACE,
                fields.ID_FIELD: space_id,
                fields.ATTRIBUTES_FIELD: {fields.SPACE_TYPE_FIELD: kind},
            },
            "relations": {
                "owner": {
                    fields.TYPE_FIELD: "user",
                    fields.ID_FIELD: actor.user_id,
                }
            },
            "operation": fields.Operation.CREATE,
            "change_type": "resource_added",
            "context": {
                "source_service": "pytests",
                "event_type": "SPACE_CREATED",
            },
        }
        return self.api.update_resource(
            body, token=self.token, x_telegram_user_id=actor.telegram_id
        )


@pytest.fixture()
def writer(
    openfga: httpx.Client,
    login: str,
    auth_service_v0_api_client: AuthServiceV0APIClient,
) -> Iterator[SpaceWriter]:
    """Предоставляет клиент синхронизации, двух временных пользователей и два UUID пространств.

    Регистрирует пользователей в PostgreSQL и заранее планирует очистку связей
    пользователей и пространств в OpenFGA. После теста удаляет эти связи и временных
    пользователей. Если одна операция очистки завершится ошибкой, остальные всё равно
    будут вызваны.
    """
    object_ids = (str(uuid4()), str(uuid4()))
    with ExitStack() as cleanup:
        actors = cleanup.enter_context(
            decision_actors.registered_actors(
                (decision.Role.EDITOR, decision.Role.OUTSIDER)
            )
        )
        for actor in actors.values():
            cleanup.callback(
                remove_resource_relations, openfga, f"user:{actor.user_id}"
            )
        for resource_id in object_ids:
            cleanup.callback(remove_resource_relations, openfga, f"space:{resource_id}")
        yield SpaceWriter(auth_service_v0_api_client, login, actors, object_ids)


@pytest.fixture()
def hundred_spaces(
    openfga: httpx.Client, actors: dict[decision.Role, decision.Actor]
) -> Iterator[SpaceOwners]:
    """Подготавливает в OpenFGA 100 общих пространств для пакетной проверки права удаления.

    Из них 43 принадлежат проверяемому пользователю, 57 — другому. В двух порциях
    OpenFGA по 50 проверок разрешения и отказы следуют в разном порядке, чтобы выявить
    ошибки сопоставления результатов между порциями.

    Передаёт тесту упорядоченные пары UUID пространства и владельца. После теста
    удаляет созданные отношения из OpenFGA.
    """
    graph = [(str(uuid4()), actors[role].user_id) for role in SPACE_OWNERS]
    keys = []
    for space_id, owner_id in graph:
        space = f"space:{space_id}"
        keys.append(decisions.relation("user:*", space_model.SpaceType.SHARED, space))
        keys.append(
            decisions.relation(f"user:{owner_id}", fields.Relation.OWNER, space)
        )
    with (
        decisions.seeded_relations(openfga, keys[:WRITE_LIMIT]),
        decisions.seeded_relations(openfga, keys[WRITE_LIMIT:]),
    ):
        yield graph
