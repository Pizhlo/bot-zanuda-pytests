"""Пользователи и данные для формирования запросов на проверку прав через decisions/check."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import uuid4

from src.common import fields

type DecisionPayload = dict[str, Any]
type DecisionAttributes = Mapping[str, str | list[str]]


class Consistency(StrEnum):
    """Режим согласованности, передаваемый в options.consistency запроса decisions/check."""

    HIGHER_CONSISTENCY = "higher_consistency"
    MINIMIZE_LATENCY = "minimize_latency"


class DecisionReasonCode(StrEnum):
    """Код причины решения, возвращаемый API и сохраняемый в PostgreSQL."""

    ALLOWED_VIA_FGA_RELATION = "allowed_via_fga_relation"
    DENIED_BY_FGA_RELATION = "denied_by_fga_relation"
    ALLOWED_FIELDS = "allowed_fields"
    FORBIDDEN_FIELDS = "forbidden_fields"
    ALLOWED_FOR_REGISTERED_USER = "allowed_for_registered_user"
    FIRST_PERSONAL_SPACE = "first_personal_space"
    PERSONAL_SPACE_ALREADY_EXISTS = "personal_space_already_exists"
    PROTECTED_SPACE_OWNER = "protected_space_owner"


class Role(StrEnum):
    """Обозначает роль в тестовом пространстве. OUTSIDER зарегистрирован в БД и не имеет членства."""

    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"
    OUTSIDER = "outsider"


@dataclass(frozen=True)
class Actor:
    """Связывает внутренний UUID пользователя с Telegram ID из доверенного HTTP-заголовка."""

    user_id: str
    telegram_id: str


def decision_request(  # noqa: WPS211 — две независимые группы атрибутов API
    actor: Actor,
    action: str,
    kind: str,
    object_id: str,
    *,
    action_attributes: DecisionAttributes | None = None,
    resource_attributes: DecisionAttributes | None = None,
) -> DecisionPayload:
    """Формирует запрос на проверку права пользователя выполнить одно действие.

    В пакете будет один элемент с check_id one. Каждый вызов создаёт новый request_id,
    поэтому для повторной проверки с прежним идентификатором отправляют то же тело.
    """
    check = decision_check(
        "one",
        action,
        kind,
        object_id,
        action_attributes=action_attributes,
        resource_attributes=resource_attributes,
    )
    return decision_batch(actor, [check])


def decision_check(  # noqa: WPS211 — идентификатор и атрибуты действия и ресурса
    check_id: str,
    action: str,
    kind: str,
    object_id: str,
    *,
    action_attributes: DecisionAttributes | None = None,
    resource_attributes: DecisionAttributes | None = None,
) -> DecisionPayload:
    """Формирует элемент checks с действием, ресурсом и заданным клиентом check_id."""
    return {
        fields.CHECK_ID_FIELD: check_id,
        fields.ACTION_FIELD: {
            fields.NAME_FIELD: action,
            fields.ATTRIBUTES_FIELD: action_attributes or {},
        },
        fields.RESOURCE_FIELD: {
            fields.TYPE_FIELD: kind,
            fields.ID_FIELD: object_id,
            fields.ATTRIBUTES_FIELD: resource_attributes or {},
        },
    }


def decision_batch(actor: Actor, checks: list[DecisionPayload]) -> DecisionPayload:
    """Формирует пакет проверок одного пользователя с новым request_id.

    Сохраняет исходный порядок действий, включает выдачу причин решений и задаёт
    режим higher_consistency для проверки отношений.
    """
    return {
        fields.REQUEST_ID_FIELD: str(uuid4()),
        fields.SUBJECT_FIELD: {
            fields.TYPE_FIELD: fields.ResourceType.USER,
            fields.ID_FIELD: actor.user_id,
        },
        fields.CHECKS_FIELD: checks,
        fields.OPTIONS_FIELD: {
            fields.INCLUDE_REASONS_FIELD: True,
            fields.CONSISTENCY_FIELD: Consistency.HIGHER_CONSISTENCY,
        },
    }
