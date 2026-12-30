"""Некорректные поля и ключи JSON в запросах на проверку прав."""

import json
from enum import Enum
from typing import Any, NamedTuple
from uuid import UUID

from parameters.auth_service import decisions as actions
from src.common import fields
from src.models.decision import DecisionPayload


class Omit(Enum):
    FIELD = "omit"


class InvalidField(NamedTuple):
    """Задаёт изменение поля запроса и ожидаемое сообщение об ошибке.

    Пути к полям действия и ресурса задаются относительно первой проверки.
    Остальные пути отсчитываются от корня запроса.
    """

    path: str
    supplied: Any
    message: str
    action: str = actions.READ

    @property
    def per_check(self) -> bool:
        """Определяет, относится ли поле к действию или ресурсу внутри элемента checks."""
        return self.path.split(".")[0] in {"action", "resource"}

    @property
    def expected_message(self) -> str:
        """Возвращает ожидаемое сообщение об ошибке с префиксом checks[0] для полей действия и ресурса."""
        return f"checks[0].{self.message}" if self.per_check else self.message


def json_member(key: str, member_value: Any) -> str:
    """Кодирует пару независимо от остальных полей, чтобы сохранить повторные ключи."""
    return f"{json.dumps(key)}: {json.dumps(member_value)}"


class InvalidKey(NamedTuple):
    """Задаёт варианты написания одного ключа JSON и ожидаемое место ошибки в запросе."""

    field: str
    keys: tuple[str, ...]
    location: str
    parent: str | None = None
    first_value: str | None = None

    @property
    def has_body_id(self) -> bool:
        return self.field != fields.REQUEST_ID_FIELD

    def encode(self, body: DecisionPayload) -> bytes:
        """Возвращает тело запроса в виде байтов JSON с заданными вариантами ключа.

        Проверяет, что исходную пару можно найти однозначно, и заменяет её в готовом
        тексте JSON. Так в одном объекте сохраняются даже полностью одинаковые ключи.
        """
        container = body
        if self.parent:
            container = body[fields.CHECKS_FIELD][0][self.parent]
        original = container[self.field]
        member = json_member(self.field, original)
        replacements = [json_member(key, original) for key in self.keys]
        if self.first_value is not None:
            replacements[0] = json_member(self.keys[0], self.first_value)
        raw = json.dumps(body)
        assert raw.count(member) == 1 and replacements != [member]
        return raw.replace(member, ", ".join(replacements), 1).encode()


INVALID_KEYS = (
    InvalidKey("subject", ("Subject",), "body"),
    InvalidKey(
        fields.NAME_FIELD,
        (fields.NAME_FIELD, fields.NAME_FIELD),
        "checks[0].action.name",
        fields.ACTION_FIELD,
    ),
    InvalidKey(
        fields.NAME_FIELD,
        ("NAME", fields.NAME_FIELD),
        "checks[0].action",
        fields.ACTION_FIELD,
        "delete",
    ),
    InvalidKey(
        fields.REQUEST_ID_FIELD,
        (fields.REQUEST_ID_FIELD, fields.REQUEST_ID_FIELD),
        fields.REQUEST_ID_FIELD,
    ),
    InvalidKey(
        fields.REQUEST_ID_FIELD,
        ("REQUEST_ID", fields.REQUEST_ID_FIELD),
        "body",
    ),
)
"""Зритель запрашивает проверку права чтения пространства. Неоднозначные ключи
приводят к HTTP 400 Bad Request с кодом invalid_request и событию об ошибке
на этапе decode_request в RabbitMQ. Решение не сохраняется.

- Subject вместо subject даёт ошибку корневого объекта body.
- Два одинаковых ключа name дают ошибку checks[0].action.name. Если NAME и name
  задают разные действия, ошибка относится к checks[0].action.
- При повторе request_id или сочетании REQUEST_ID и request_id сервис использует
  X-Request-ID из заголовка для ответа и аудита и опускает request_id в теле ответа.
"""


PRIVATE_VALUE = "test-sensitive-marker"
INVALID_FIELDS = (
    *(
        InvalidField(path, supplied, f"{path} must be a nonzero UUID")
        for path in (fields.REQUEST_ID_FIELD, "subject.id", "resource.id")
        for supplied in (Omit.FIELD, str(UUID(int=0)), PRIVATE_VALUE)
    ),
    InvalidField("resource.id", "", "resource.id must be a nonzero UUID"),
    InvalidField(
        fields.ACTION_FIELD_MASK_PATH,
        None,
        "action.attributes.field_mask must not be null",
    ),
    InvalidField(
        fields.ACTION_FIELD_MASK_PATH,
        None,
        "action.attributes.field_mask must not be null",
        action=fields.Operation.UPDATE,
    ),
    InvalidField("subject", Omit.FIELD, "subject.id must be a nonzero UUID"),
    InvalidField("subject.type", Omit.FIELD, "subject.type must be user"),
    InvalidField("subject.type", "service", "subject.type must be user"),
    InvalidField("resource", Omit.FIELD, "resource.id must be a nonzero UUID"),
    InvalidField("resource.type", Omit.FIELD, "resource.type is required"),
    InvalidField("action", Omit.FIELD, "action.name is required"),
    InvalidField("action.name", Omit.FIELD, "action.name is required"),
    InvalidField(
        "subject.relation", PRIVATE_VALUE, "subject contains an unknown field"
    ),
    InvalidField(
        "subject.attributes.is_admin",
        True,
        "subject.attributes contains an unknown field",
    ),
    InvalidField("user_id", PRIVATE_VALUE, "body contains an unknown field"),
    InvalidField("resource.id", None, "resource.id must not be null"),
    InvalidField("subject", None, "subject must not be null"),
    InvalidField(
        fields.ACTION_FIELD_MASK_PATH,
        PRIVATE_VALUE,
        "action.attributes.field_mask must be an array",
    ),
    InvalidField(
        fields.ACTION_FIELD_MASK_PATH,
        ["title", 42],
        "action.attributes.field_mask[1] must be a string",
    ),
    InvalidField(
        "options.consistency",
        PRIVATE_VALUE,
        "options.consistency must be higher_consistency or minimize_latency",
    ),
    InvalidField(
        "options.include_reasons",
        PRIVATE_VALUE,
        "options.include_reasons must be a boolean",
    ),
    InvalidField("options", None, "options must not be null"),
    InvalidField(
        "subject.attributes.telegram_user_id",
        "0123",
        "subject.attributes.telegram_user_id must be a positive decimal int64 without spaces, signs or leading zeros",
    ),
)
"""После аутентификации владельца ошибка разбора JSON даёт HTTP 400 Bad Request
с кодом invalid_request и событие аудита в RabbitMQ с этапом decode_request.

- Пропущенный, нулевой или некорректный UUID отклоняется. При ошибке request_id
  для связи с аудитом используется X-Request-ID из заголовка.
- Для полей действия и ресурса путь начинается с checks[0]. Это относится
  и к отсутствующим полям, и к null, и к неверному типу маски или её элемента.
- Ошибки subject, options и диагностического Telegram ID указывают путь от корня.
  Неизвестное поле обозначается путём объекта, в котором оно обнаружено.
"""
